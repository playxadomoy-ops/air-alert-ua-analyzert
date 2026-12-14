"""Dialog for picking ONE primary oblast out of the selected oblasts."""

from __future__ import annotations

from typing import Callable, Optional

import flet as ft

from app.ui.theme import colors as theme


def build_primary_region_dialog(
    candidates: list[str],
    current: str,
    on_choose: Callable[[str], None],
    on_cancel: Optional[Callable[[], None]] = None,
    title: str = "Головна область",
    explanation: str = "Рівень ризику на головному екрані рахується лише для цієї області.",
    modal: bool = False,
) -> ft.AlertDialog:
    """A radio list of ``candidates``; the dialog closes itself, then calls ``on_choose``/``on_cancel``."""
    group = ft.RadioGroup(
        value=current if current in candidates else None,
        content=ft.Column(
            tight=True,
            spacing=0,
            scroll=ft.ScrollMode.AUTO,
            height=min(320, 48 * len(candidates) + 8),
            controls=[ft.Radio(value=name, label=name, active_color=theme.ACCENT_BLUE) for name in candidates],
        ),
    )
    error = ft.Text("", size=11, color=theme.WARNING_COLOR)
    dialog = ft.AlertDialog(modal=modal, title=ft.Text(title))

    def close() -> None:
        dialog.open = False
        if dialog.page is not None:
            dialog.page.update()

    def choose(_: object = None) -> None:
        if not group.value:
            error.value = "Оберіть область зі списку."
            if error.page is not None:
                error.update()
            return
        close()
        on_choose(group.value)

    def cancel(_: object = None) -> None:
        close()
        if on_cancel is not None:
            on_cancel()

    dialog.content = ft.Column(
        tight=True,
        spacing=8,
        controls=[ft.Text(explanation, size=12, color=theme.TEXT_SECONDARY), group, error],
    )
    dialog.actions = [
        ft.TextButton("Скасувати", on_click=cancel),
        ft.TextButton("Обрати", on_click=choose),
    ]
    # Exposed so callers (and tests) can drive the buttons without a running page.
    dialog.data = {"choose": choose, "cancel": cancel, "group": group}
    return dialog
