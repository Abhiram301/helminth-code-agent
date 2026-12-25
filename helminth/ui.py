import sys
from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout.containers import Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.styles import Style
from prompt_toolkit import prompt

def ask_slider(title: str, options: list, descriptions: list, default_index: int = 0) -> str:
    current_index = [default_index]
    
    bindings = KeyBindings()

    @bindings.add('left')
    def _(event):
        current_index[0] = max(0, current_index[0] - 1)

    @bindings.add('right')
    def _(event):
        current_index[0] = min(len(options) - 1, current_index[0] + 1)

    @bindings.add('enter')
    def _(event):
        event.app.exit(result=options[current_index[0]])
        
    @bindings.add('c-c')
    def _(event):
        event.app.exit(result=None)

    def get_formatted_text():
        idx = current_index[0]
        n = len(options)
        spacing = 14
        
        # Row 1: Track
        track = []
        for i in range(n):
            if i == idx:
                track.append(("class:pointer", "◉"))
            else:
                track.append(("class:track", "○"))
            if i < n - 1:
                track.append(("class:track", "─" * spacing))
                
        left_arrow = "◂  " if idx > 0 else "   "
        right_arrow = "  ▸" if idx < n - 1 else "   "
        
        row1 = [("class:title", f"{title:<8}")] + [("class:arrow", left_arrow)] + track + [("class:arrow", right_arrow), ("", "\n")]
        
        # Row 2: Labels
        line2_chars = [" "] * (11 + n * 15 + 10)
        line2_styles = [""] * len(line2_chars)
        
        for i, opt in enumerate(options):
            center = 11 + i * 15
            start = center - len(opt) // 2
            style = "class:label_active" if i == idx else "class:label"
            for j, char in enumerate(opt):
                if 0 <= start + j < len(line2_chars):
                    line2_chars[start + j] = char
                    line2_styles[start + j] = style
                    
        grouped_row2 = []
        current_style = line2_styles[0]
        current_str = ""
        for char, st in zip(line2_chars, line2_styles):
            if st == current_style:
                current_str += char
            else:
                if current_str:
                    grouped_row2.append((current_style, current_str))
                current_style = st
                current_str = char
        if current_str:
            grouped_row2.append((current_style, current_str.rstrip()))
        grouped_row2.append(("", "\n"))
        
        # Row 3: Description
        desc = descriptions[idx]
        row3 = [("", " " * 8), ("class:desc", desc), ("", "\n")]
        
        return row1 + grouped_row2 + row3

    style = Style.from_dict({
        "title": "bold #5f87ff",
        "pointer": "bold #10b981", 
        "track": "#6b7280",
        "arrow": "bold #10b981",
        "label": "#6b7280",
        "label_active": "bold #f8fafc",
        "desc": "italic #9ca3af",
    })

    layout = Layout(
        Window(
            content=FormattedTextControl(get_formatted_text),
            height=3,
        )
    )

    app = Application(
        layout=layout,
        key_bindings=bindings,
        style=style,
        full_screen=False,
    )

    return app.run()
