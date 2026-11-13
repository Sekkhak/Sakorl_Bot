"""
User facing message templates (HTML parse mode).

Keeping the copy in one module makes the bot's voice consistent and lets the
wording be reviewed without reading handler logic.
"""

import html
from typing import Dict, List, Optional
from core.topics import Topic, TopicRegistry


def welcome_message(first_name: str, community_name: str, welcome_extra: str = "") -> str:
    """The welcome message shown the first time a user contacts the bot."""
    lines = [
        f"👋 <b>Welcome{', ' + html.escape(first_name) if first_name else ''}!</b>",
        "",
        f"I am the <b>{html.escape(community_name)}</b> notification bot. "
        "I watch the community group and send you a private message whenever "
        "something is posted that matches <b>your</b> interests — so you can "
        "skip the noise and still never miss an opportunity.",
        "",
        "🔔 <b>How it works</b>",
        "1. Pick the topics you care about below.",
        "2. I save you to the notification list of each topic you chose.",
        "3. Every new post in those topics lands straight in this chat.",
        "",
        "You can change your selection at any time with /topics, "
        "review it with /mysubs, or stop everything with /stop.",
    ]
    if welcome_extra and welcome_extra.strip():
        lines.extend(["", welcome_extra.strip()])
    return "\n".join(lines)


def interest_prompt(registry: TopicRegistry, selected: Optional[List[int]] = None) -> str:
    """The prompt that asks the user which topics (fields, event types) to follow."""
    selected = selected or []
    groups = registry.grouped()

    lines = [
        "🎯 <b>What are you interested in?</b>",
        "",
        "Tap every topic you want to be notified about — you can choose as "
        "many as you like. Tap again to remove one.",
    ]

    if len(groups) > 1:
        lines.append("")
        for category, topics in groups.items():
            names = ", ".join(html.escape(topic.name) for topic in topics)
            lines.append(f"• <b>{html.escape(category)}:</b> {names}")

    lines.extend([
        "",
        f"✅ <b>Selected:</b> {len(selected)} of {len(registry)} topic(s)",
        "",
        "<i>When you are done, press “Save my interests”.</i>",
    ])
    return "\n".join(lines)


def subscription_summary(registry: TopicRegistry, thread_ids: List[int]) -> str:
    """Confirmation of what the user is currently subscribed to."""
    labels = registry.labels_for(thread_ids)
    if not labels:
        return (
            "🔕 <b>You are not subscribed to any topic yet.</b>\n\n"
            "Use /topics to choose the subjects you want to hear about."
        )

    lines = [
        "🔔 <b>Your notification list</b>",
        "",
        "You will receive every new post from:",
    ]
    lines.extend(f"• {html.escape(label)}" for label in labels)
    lines.extend([
        "",
        "Use /topics to change this selection, or /stop to unsubscribe from everything.",
    ])
    return "\n".join(lines)


def saved_message(registry: TopicRegistry, thread_ids: List[int]) -> str:
    """Shown after the user presses 'Save my interests'."""
    labels = registry.labels_for(thread_ids)
    if not labels:
        return (
            "🔕 <b>Saved — but your list is empty.</b>\n\n"
            "You will not receive any notifications. Use /topics whenever you "
            "want to pick some interests."
        )

    lines = [
        "✅ <b>All set!</b>",
        "",
        "You are now on the notification list for:",
    ]
    lines.extend(f"• {html.escape(label)}" for label in labels)
    lines.extend([
        "",
        "I will message you here as soon as a matching post goes up. 🎉",
    ])
    return "\n".join(lines)


def help_message(registry: TopicRegistry, community_name: str) -> str:
    """Detailed usage guide."""
    topic_lines = "\n".join(
        f"• {html.escape(topic.label)} — <i>{html.escape(topic.category)}</i>"
        for topic in registry
    ) or "• <i>No topics have been configured yet.</i>"

    return (
        f"📖 <b>{html.escape(community_name)} Notification Bot — Guide</b>\n\n"
        "<b>What I do</b>\n"
        "I forward new posts from the community group to you privately, but only "
        "for the topics you subscribed to.\n\n"
        "<b>Available topics</b>\n"
        f"{topic_lines}\n\n"
        "<b>Commands</b>\n"
        "• /start — welcome message and interest picker\n"
        "• /topics — choose or change your interests\n"
        "• /mysubs — show your current notification list\n"
        "• /stop — unsubscribe from every topic\n"
        "• /id — show your Telegram ID and this chat's ID\n"
        "• /help — this guide\n\n"
        "<b>Good to know</b>\n"
        "• Telegram only lets a bot message you after <b>you</b> have started "
        "this chat — which you already did, so you are good to go.\n"
        "• If you block me, you are quietly removed from the delivery list. "
        "Send /start again to resume.\n"
        "• Notifications are sent as they are posted; there is no digest or delay."
    )


def post_header(topic: Topic, community_name: str) -> str:
    """Small caption prepended to a relayed post when controls are disabled."""
    return (
        f"🆕 <b>New post in {html.escape(topic.name)}</b>\n"
        f"<i>{html.escape(community_name)}</i>"
    )


def no_topics_configured() -> str:
    """Shown to users when the operator has not configured a Telegram Topic List."""
    return (
        "🚧 <b>Nothing to subscribe to yet</b>\n\n"
        "The topic list has not been set up on the server side. "
        "Please try again later — an administrator has been made aware."
    )


def unsubscribed_all_message() -> str:
    return (
        "🔕 <b>You have been removed from every notification list.</b>\n\n"
        "You will not receive any more posts from me. "
        "Send /topics whenever you want to subscribe again — no hard feelings. 👋"
    )


def unsubscribed_topic_message(topic: Topic) -> str:
    return (
        f"🔕 Removed you from <b>{html.escape(topic.name)}</b>.\n\n"
        "Use /mysubs to review the rest of your notification list."
    )


def admin_stats_message(
    registry: TopicRegistry,
    counts: Dict[int, int],
    totals: Dict[str, int],
    status: Dict[str, object]
) -> str:
    """Operational summary for administrators."""
    topic_lines = "\n".join(
        f"• {html.escape(topic.label)}: <b>{counts.get(topic.thread_id, 0)}</b> subscriber(s) "
        f"<code>[thread {topic.thread_id}]</code>"
        for topic in registry
    ) or "• <i>No topics configured.</i>"

    return (
        "📊 <b>Newsletter Statistics</b>\n\n"
        "<b>Newsletter Lists</b>\n"
        f"{topic_lines}\n\n"
        "<b>Audience</b>\n"
        f"• Users who contacted the bot: <b>{totals.get('known_users', 0)}</b>\n"
        f"• Active subscribers: <b>{totals.get('active_subscribers', 0)}</b>\n"
        f"• Blocked / unreachable: <b>{totals.get('blocked', 0)}</b>\n"
        f"• Contacted but not subscribed: <b>{totals.get('idle', 0)}</b>\n\n"
        "<b>Server</b>\n"
        f"• Polling state: <code>{html.escape(str(status.get('state', 'unknown')))}</code>\n"
        f"• Uptime: <code>{html.escape(str(status.get('uptime_human', 'n/a')))}</code>\n"
        f"• Posts relayed this session: <b>{status.get('relayed_posts', 0)}</b>\n"
        f"• Messages delivered this session: <b>{status.get('delivered_messages', 0)}</b>"
    )
