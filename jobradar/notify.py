"""Telegram delivery.

Every interpolated value is HTML-escaped before it reaches the message body.
Job titles and company names are attacker-adjacent text — they come from
whoever wrote the posting — and an unescaped '&' alone is enough to make
Telegram reject the whole send with a 400.
"""

import html
import time
import urllib.parse
from datetime import datetime, timezone

from . import config, http, log

_log = log.get(__name__)

API_ROOT = "https://api.telegram.org/bot{token}/{method}"
API_TEMPLATE = "https://api.telegram.org/bot{token}/sendMessage"

# Telegram's binding limit here is not the per-second one — it is roughly
# 20 messages per MINUTE to a single group, and the alerts go to a group.
#
# This used to be 1.2s, i.e. 50/minute, which was over that limit and got away
# with it only because MAX_MESSAGES_PER_RUN was 12: a dozen messages never ran
# long enough for the per-minute window to bite. Raising the cap removed that
# accident, so the pace has to be honest. 3.2s is ~18.75/minute — under 20 with
# margin for the retry backoff.
#
# The cost is nothing that matters: 40 messages take about two minutes of a
# workflow run that is otherwise idle. A 429 mid-batch, by contrast, costs the
# rest of the batch. Move this and MAX_MESSAGES_PER_RUN together.
SEND_PAUSE_SECONDS = 3.2

# Telegram hard-caps message bodies at 4096 characters.
MAX_BODY = 4000


class ChatIdUnavailable(RuntimeError):
    """getUpdates came back with nothing we can turn into a chat id."""


def describe_bot(token: str) -> dict:
    """getMe — cheap way to prove a token is real before using it."""
    payload = http.get_json(API_ROOT.format(token=token, method="getMe"))
    return payload.get("result") or {}


def resolve_chat_id(token: str) -> str:
    """Derive the chat id from the bot's pending updates.

    Telegram will not hand out a chat id until the chat exists, so this only
    works after you have sent the bot at least one message. Saves the user
    hand-parsing getUpdates JSON, and — because it runs on the Actions runner
    too — means TELEGRAM_CHAT_ID does not have to be configured at all.

    Caveat worth knowing: getUpdates only retains ~24h of history, and long
    polling elsewhere consumes it. Once resolved, setting the id as a secret is
    strictly more robust than resolving it every run.
    """
    payload = http.get_json(API_ROOT.format(token=token, method="getUpdates"))
    results = payload.get("result") or []
    if not results:
        raise ChatIdUnavailable(
            "getUpdates returned an empty result array. Open Telegram, send "
            "your bot any message (e.g. 'hi'), then run this again."
        )

    # Scan every update rather than trusting result[0]: a /start arrives as
    # my_chat_member rather than message, and that would otherwise look like
    # a failure.
    found: list[str] = []
    for update in results:
        for field in ("message", "edited_message", "channel_post", "my_chat_member"):
            container = update.get(field) or {}
            chat_id = (container.get("chat") or {}).get("id")
            if chat_id is not None and str(chat_id) not in found:
                found.append(str(chat_id))

    if not found:
        raise ChatIdUnavailable(
            f"got {len(results)} update(s) but none carried a chat id. "
            "Send your bot a plain text message and retry."
        )

    # More than one chat means other people have messaged the bot — which now
    # happens whenever its link is shared. Picking the first would silently
    # deliver someone's job alerts to a stranger, so refuse and make the
    # operator choose. Guessing is the one thing this must not do.
    if len(found) > 1:
        raise ChatIdUnavailable(
            f"getUpdates shows {len(found)} different chats ({', '.join(found)}) "
            "— the bot cannot tell which one is yours. Set TELEGRAM_CHAT_ID "
            "explicitly to the one you want alerts delivered to."
        )

    return found[0]


def check_chat(token: str, chat_id: str) -> list[str]:
    """Report whether the bot can actually post to `chat_id`.

    Exists because a misconfigured destination fails *quietly*: sendMessage
    raises, the error is logged, the run still succeeds, and the result is a
    silent evening indistinguishable from a slow week. Better to answer
    "can you post here?" before pointing the live secret at somewhere new.

    Read-only — it posts nothing. Returns human-readable findings.
    """
    findings = []

    try:
        bot = describe_bot(token)
        bot_id = bot.get("id")
        findings.append(f"OK    token valid — bot is @{bot.get('username', '?')}")
    except http.HttpError as exc:
        return [f"FAIL  token rejected by Telegram: {exc}"]

    try:
        chat = (http.get_json(
            API_ROOT.format(token=token, method="getChat"),
            params={"chat_id": chat_id},
        ).get("result") or {})
    except http.HttpError as exc:
        findings.append(f"FAIL  cannot see {chat_id}: {exc}")
        findings.append("      Check the name is exact, and that the channel is "
                        "public (a private one needs its numeric -100... id).")
        return findings

    kind = chat.get("type", "?")
    findings.append(
        f"OK    found {kind} {chat.get('title') or chat.get('username') or chat_id!r} "
        f"(numeric id {chat.get('id')})"
    )

    # Being able to see a public channel proves nothing about posting to it —
    # that needs administrator rights, and this is the step people miss.
    try:
        member = (http.get_json(
            API_ROOT.format(token=token, method="getChatMember"),
            params={"chat_id": chat_id, "user_id": bot_id},
        ).get("result") or {})
    except http.HttpError as exc:
        findings.append(f"FAIL  cannot read the bot's membership: {exc}")
        return findings

    status = member.get("status")

    # What counts as "can post" depends on the kind of chat, and conflating
    # them produces a confident wrong answer:
    #
    #   channel          broadcast-only; posting needs admin + can_post_messages
    #   group/supergroup any member may post; can_post_messages is not set here
    #                    at all (the API documents it as channels-only), so
    #                    requiring it fails a chat that works perfectly
    #   private          a direct chat with you; nothing to grant
    if status in ("left", "kicked"):
        findings.append(f"FAIL  bot is not in this {kind} (status '{status}') — "
                        "add it first")
    elif kind == "private":
        findings.append("OK    private chat — no permissions needed")
    elif kind == "channel":
        if status != "administrator":
            findings.append(f"FAIL  bot's status is '{status}', not administrator. "
                            "A channel only accepts posts from admins.")
        elif not member.get("can_post_messages"):
            findings.append("FAIL  bot is an administrator but lacks 'Post "
                            "Messages' — enable that permission")
        else:
            findings.append("OK    bot is an administrator and can post messages")
    else:
        # Group or supergroup. Admin is not required; being present is enough
        # unless the group restricts sending for everyone.
        findings.append(f"OK    bot is a '{status}' of this {kind} and may post")

    return findings


def humanise_age(iso: str | None) -> str:
    """'3h ago' from an ISO timestamp; 'recently' when we cannot tell."""
    if not iso:
        return "recently"
    try:
        stamp = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return "recently"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)

    seconds = (datetime.now(timezone.utc) - stamp).total_seconds()
    if seconds < 0:
        return "just now"
    minutes = seconds / 60
    if minutes < 60:
        return f"{int(minutes)}m ago"
    hours = minutes / 60
    if hours < 24:
        return f"{int(hours)}h ago"
    days = hours / 24
    if days < 30:
        return f"{int(days)}d ago"
    return f"{int(days / 30)}mo ago"


def with_signature(body: str) -> str:
    """Append the configured signature footer.

    Applied here rather than in format_job so every outgoing message carries
    it — job alerts, the first-run summary and the deferral note alike — and
    so there is exactly one place that knows the footer exists.

    The body is trimmed to leave room for the footer, because Telegram rejects
    the whole message over 4096 characters rather than truncating it.
    """
    signature = (config.SIGNATURE or "").strip()
    if not signature:
        return body[:MAX_BODY]

    # quote=False keeps apostrophes literal — they are not special in HTML
    # text content, and "Abdullah&#x27;s" is needless noise in the source.
    footer = f"\n\n<i>— {html.escape(signature, quote=False)}</i>"
    return body[: MAX_BODY - len(footer)] + footer


# Tracking parameters that make a link unshareably long without changing where
# it goes. LinkedIn alert URLs are ~600 characters of these; stripped, the same
# job is a 45-character link.
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "trk", "trackingid", "refid", "lipi", "miditoken", "midtoken", "midsig",
    "ebp", "originalsubdomain", "position", "pagenum", "alertaction",
    "savedsearchid", "savedsearchauthtoken", "eid", "src", "source",
    "gh_src", "ref",
}


def shareable_url(url: str) -> str:
    """Strip tracking parameters so the link survives being pasted elsewhere.

    Exists because these alerts get forwarded to friends on WhatsApp. A 600
    character URL wraps badly, and some clients truncate it into a dead link.
    """
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        kept = [
            (key, value)
            for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() not in _TRACKING_PARAMS
        ]
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path,
             urllib.parse.urlencode(kept), "")
        )
    except Exception:
        return url


def _apply_lines(job, esc) -> list:
    """The apply row(s): lead with the employer's own link when there is one.

    Says which kind of link it is, because the useful thing to know before
    tapping is whether you are about to be asked to create an account.
    """
    primary = job.best_url if config.PREFER_DIRECT_APPLY else job.url
    if not primary:
        return []
    primary = shareable_url(primary)

    is_direct = bool(job.direct_url) and primary == shareable_url(job.direct_url)
    label = "Apply on company site" if is_direct else "Apply"

    # The URL goes in as PLAIN TEXT, not an anchor. Telegram auto-links it, so
    # it stays tappable — but an anchor hides the address, and copying one to
    # forward the job to someone gives them the words "Apply →" and no link.
    # These alerts get shared, so the address has to be in the text.
    lines = [f"🔗 {label}:", esc(primary)]

    limit = config.MAX_ALTERNATE_APPLY_LINKS
    if limit:
        alternates = [
            f'<a href="{esc(shareable_url(o["url"]), quote=True)}">{esc(o["publisher"] or "link")}</a>'
            for o in job.alternate_options[:limit]
        ]
        if alternates:
            lines.append("↪ also: " + " · ".join(alternates))

    return lines


def format_job(job, reason: str) -> str:
    """Build the HTML body for one posting."""
    esc = html.escape

    lines = [f"🎯 <b>{esc(job.title or 'Untitled role')}</b>"]
    lines.append(f"🏢 {esc(job.company or 'Unknown company')}")

    # Location line: city · employment type · remote flag, skipping blanks so
    # a sparse posting does not render as a row of orphan separators.
    bits = []
    if job.location:
        bits.append(f"📍 {esc(job.location)}")
    if job.employment_type:
        bits.append(esc(job.employment_type.replace("_", " ").title()))
    if job.is_remote:
        bits.append("🌍 Remote")
    if bits:
        lines.append(" · ".join(bits))

    age = humanise_age(job.posted_at)
    if job.publisher:
        lines.append(f"🕐 {esc(age)} · via {esc(job.publisher)}")
    else:
        lines.append(f"🕐 {esc(age)}")

    lines.append(f"✅ <i>{esc(reason)}</i>")

    lines.extend(_apply_lines(job, esc))

    # Blank line between every row. Telegram renders consecutive lines tightly
    # enough that a six-line alert reads as one block on a phone; the extra
    # spacing is what makes each field scannable at a glance.
    body = "\n\n".join(lines)
    return body[:MAX_BODY]


class Telegram:
    """Sender. In dry-run mode it prints and never touches the network."""

    def __init__(self, token: str, chat_id: str, admin_chat_id: str = "",
                 dry_run: bool = False, pause: float = SEND_PAUSE_SECONDS):
        self.token = token
        self.chat_id = chat_id
        # Where operational messages go. Once chat_id points at a channel of
        # friends, "run FAILED" and "still watching" are noise to everyone but
        # the person who maintains the bot — so they get their own destination,
        # defaulting to the main one when nobody has split them out.
        self.admin_chat_id = admin_chat_id or chat_id
        self.dry_run = dry_run
        self.pause = pause
        self.sent = 0
        self._not_before = 0.0

    def _send(self, body: str, target: str, label: str) -> bool:
        body = with_signature(body)

        if self.dry_run:
            # No pause here: dry runs are for reading output, not pacing it.
            print(f"\n--- telegram {label} (dry-run) " + "-" * 34)
            print(body)
            print("-" * 66)
            self.sent += 1
            return True

        if not self.token or not target:
            _log.error("cannot send: TELEGRAM_TOKEN or TELEGRAM_CHAT_ID missing")
            return False

        # Wait before a message, not after one. The caller records each delivery
        # as soon as this returns, so a pause at the end would leave a message
        # sent but unrecorded for most of the batch.
        wait = self._not_before - time.monotonic()
        if wait > 0:
            time.sleep(wait)

        try:
            http.post_json(
                API_TEMPLATE.format(token=self.token),
                {
                    "chat_id": target,
                    "text": body,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
        except http.HttpError as exc:
            _log.error("telegram send to %s failed: %s", label, exc)
            return False

        self.sent += 1
        self._not_before = time.monotonic() + self.pause
        return True

    def send_raw(self, body: str) -> bool:
        """Send one pre-formatted HTML message to the audience."""
        return self._send(body, self.chat_id, "chat")

    def send_admin(self, body: str) -> bool:
        """Send an operational message to whoever runs the bot.

        Separate from send_raw so that pointing chat_id at a shared channel
        does not start broadcasting failure notices and heartbeats to everyone
        subscribed to it.
        """
        return self._send(body, self.admin_chat_id, "admin")

    def send_job(self, job, reason: str) -> bool:
        return self.send_raw(format_job(job, reason))

    @property
    def has_private_lane(self) -> bool:
        """True when the admin chat is somewhere other than the shared one."""
        return self.admin_chat_id != self.chat_id

    def send_pick(self, job, reason: str) -> bool:
        """Send one job to the admin chat as a personal pick."""
        return self.send_admin("⭐ <b>Fits your profile</b>\n\n" + format_job(job, reason))
