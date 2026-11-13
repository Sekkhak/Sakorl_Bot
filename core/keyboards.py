"""
Inline keyboards.

Callback data namespace (kept short - Telegram caps callback_data at 64 bytes):
  sub:tog:<thread_id>   toggle a topic in the interest picker
  sub:all               subscribe to every topic
  sub:none              clear every subscription
  sub:done              save and close the picker
  sub:off:<thread_id>   unsubscribe, triggered from a delivered post
  sub:open              re-open the interest picker
  sub:noop              inert row (category headers)
"""

from typing import List, Optional
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from core.topics import Topic, TopicRegistry

CB_PREFIX = "sub"
CB_TOGGLE = f"{CB_PREFIX}:tog:"
CB_SELECT_ALL = f"{CB_PREFIX}:all"
CB_CLEAR_ALL = f"{CB_PREFIX}:none"
CB_DONE = f"{CB_PREFIX}:done"
CB_UNSUBSCRIBE = f"{CB_PREFIX}:off:"
CB_OPEN_PICKER = f"{CB_PREFIX}:open"
CB_NOOP = f"{CB_PREFIX}:noop"

# Two topics per row keeps labels readable on narrow phone screens.
TOPICS_PER_ROW = 2


def _topic_button(topic: Topic, selected: bool) -> InlineKeyboardButton:
    mark = "✅" if selected else "☑️"
    return InlineKeyboardButton(
        f"{mark} {topic.label}",
        callback_data=f"{CB_TOGGLE}{topic.thread_id}"
    )


def build_interest_picker(
    registry: TopicRegistry,
    selected: Optional[List[int]] = None,
    show_headers: bool = True
) -> InlineKeyboardMarkup:
    """
    Build the multi-select interest picker.

    Topics are grouped by their category (for example "Field" and "Event Type")
    so the user can tell the two kinds of interest apart at a glance.
    """
    selected_set = set(selected or [])
    rows: List[List[InlineKeyboardButton]] = []
    groups = registry.grouped()
    include_headers = show_headers and len(groups) > 1

    for category, topics in groups.items():
        if include_headers:
            rows.append([InlineKeyboardButton(f"— {category} —", callback_data=CB_NOOP)])
        for index in range(0, len(topics), TOPICS_PER_ROW):
            chunk = topics[index:index + TOPICS_PER_ROW]
            rows.append([
                _topic_button(topic, topic.thread_id in selected_set)
                for topic in chunk
            ])

    all_selected = len(selected_set) >= len(registry) > 0
    bulk_row: List[InlineKeyboardButton] = []
    if not all_selected:
        bulk_row.append(InlineKeyboardButton("✨ Select all", callback_data=CB_SELECT_ALL))
    if selected_set:
        bulk_row.append(InlineKeyboardButton("🧹 Clear all", callback_data=CB_CLEAR_ALL))
    if bulk_row:
        rows.append(bulk_row)

    rows.append([InlineKeyboardButton("💾 Save my interests", callback_data=CB_DONE)])
    return InlineKeyboardMarkup(rows)


def build_subscription_manage_keyboard() -> InlineKeyboardMarkup:
    """Shortcut shown under the subscription summary."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚙️ Change my interests", callback_data=CB_OPEN_PICKER)]
    ])


def build_post_controls(
    topic: Topic,
    post_link: Optional[str] = None
) -> Optional[InlineKeyboardMarkup]:
    """
    Buttons attached to a relayed post.

    Gives the reader a way back to the original discussion and a one-tap exit
    from this specific topic, which keeps unsubscribe friction low.
    """
    rows: List[List[InlineKeyboardButton]] = []
    if post_link:
        rows.append([InlineKeyboardButton("🔗 Open in group", url=post_link)])
    rows.append([
        InlineKeyboardButton(
            f"🔕 Unsubscribe from {topic.name}"[:60],
            callback_data=f"{CB_UNSUBSCRIBE}{topic.thread_id}"
        )
    ])
    return InlineKeyboardMarkup(rows) if rows else None
