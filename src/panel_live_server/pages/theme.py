"""Theme helpers for Panel Live Server pages.

This module checks the saved light or dark theme preference and creates a
button that lets users switch between themes. The preference is saved in a
cookie and browser storage so it can persist across page reloads. Other open
tabs reload when the saved theme changes.
"""

import panel as pn
import panel_material_ui as pmui
from bokeh.events import DocumentReady
from bokeh.models import CustomJS


def dark_mode_enabled() -> bool:
    """Check if dark mode is enabled in the current Panel session."""
    return pn.state.cookies.get("pls_theme", "dark") == "dark"


def make_theme_toggle(dark: bool):
    """Create a toggle that persists the selected theme across app routes."""
    icon = "light_mode" if dark else "dark_mode"
    label = "Switch to light mode" if dark else "Switch to dark mode"

    if doc := pn.state.curdoc:
        doc.js_on_event(
            DocumentReady,
            CustomJS(
                args={"icon": icon, "label": label},
                code="""
                    const themeButton = Array.from(document.querySelectorAll("button"))
                        .find((button) => button.textContent.trim() === icon);
                    if (themeButton) themeButton.setAttribute("aria-label", label);

                    window.addEventListener("storage", (event) => {
                        if (event.key === "pls_theme") {
                            window.location.reload();
                        }
                    });
                """,
            ),
        )

    button = pmui.IconButton(
        icon=icon,
        color="light",
    )
    button.js_on_click(
        args={"theme": "light" if dark else "dark"},
        code="""
            document.cookie = "pls_theme=" + theme + "; path=/; max-age=31536000; SameSite=Lax";
            localStorage.setItem("pls_theme", theme);
            window.location.reload();
        """,
    )
    return button
