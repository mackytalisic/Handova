"""The History tab: sent/received transfer log, backed by fb_core's shared History store."""
from ..common import *
from ..state import HIST

# ---------------------------------------------------------------- history page
RESULT = {"complete": ("✔ Complete", "ok"), "interrupted": ("⚠ Interrupted", "warn"),
          "failed": ("✖ Failed", "bad"), "cancelled": ("Cancelled", "none")}


def fmt_ts(ts):
    return time.strftime("%Y-%m-%d  %H:%M", time.localtime(ts))


class HistoryPage(ctk.CTkFrame):
    SPEC = {
        "sent": [("ts", "Time", 150, "w"), ("device", "Device", 190, "w"), ("share", "Share", 110, "w"),
                 ("file", "File", 270, "w"), ("size", "Size", 120, "e"), ("result", "Result", 110, "w")],
        "received": [("ts", "Time", 150, "w"), ("src", "From", 140, "w"), ("what", "What", 230, "w"),
                     ("files", "Files", 60, "e"), ("size", "Size", 90, "e"), ("result", "Result", 115, "w"),
                     ("dest", "Saved to", 200, "w")],
    }

    def __init__(self, app):
        super().__init__(app.body, fg_color="transparent")
        self.app = app
        self.rows = {"sent": [], "received": []}
        self.panels = {}
        self._seen = -1
        ctk.CTkLabel(self, text="History", font=F(26, True)).pack(anchor="w")
        ctk.CTkLabel(self, text="Everything you sent and received, saved on this PC.", text_color=MUTED,
                     font=F(13)).pack(anchor="w", pady=(0, 12))
        self.seg = ctk.CTkSegmentedButton(self, values=["Sent", "Received"], command=self.switch, height=34,
                                          selected_color=ACCENT, unselected_color=CARD2, fg_color=CARD2)
        self.seg.set("Sent")
        self.seg.pack(anchor="w", pady=(0, 12))
        for kind in ("sent", "received"):
            self.panels[kind] = self._panel(kind)
        self.switch("Sent")
        self.after(1500, self._tick)

    def _panel(self, kind):
        box = card(self)
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 8))
        count = ctk.CTkLabel(top, text="", text_color=MUTED, font=F(12))
        count.pack(side="left")
        button(top, "🗑  Clear history", lambda k=kind: self.clear(k), "danger", 140).pack(side="right")
        if kind == "received":
            button(top, "Open folder", self.open_folder, "ghost", 110).pack(side="right", padx=8)
        spec = self.SPEC[kind]
        f, tree, ph = make_tree(box, [c[0] for c in spec],
                                "Nothing sent yet" if kind == "sent" else "Nothing downloaded yet",
                                show="headings", selectmode="browse")
        for c, t, w, a in spec:
            tree.heading(c, text=t, anchor=a)
            tree.column(c, width=w, anchor=a, stretch=(c in ("file", "what")))
        for tag, col in (("ok", TEXT), ("warn", WARN), ("bad", BAD), ("none", MUTED)):
            tree.tag_configure(tag, foreground=col)
        f.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        return {"box": box, "tree": tree, "ph": ph, "count": count}

    def switch(self, v):
        for p in self.panels.values():
            p["box"].pack_forget()
        self.panels[v.lower()]["box"].pack(fill="both", expand=True)

    def refresh(self):
        self._seen = HIST.version
        for kind in ("sent", "received"):
            p, items = self.panels[kind], HIST.items(kind)
            self.rows[kind] = items[:1000]
            p["tree"].delete(*p["tree"].get_children())
            for i, e in enumerate(self.rows[kind]):
                res, tag = RESULT.get(e.get("status"), ("", "none"))
                if kind == "sent":
                    size = human(e.get("bytes", 0))
                    if e.get("status") == "interrupted" and e.get("size"):
                        size += f" / {human(e['size'])}"
                    vals = (fmt_ts(e["ts"]), e.get("device", e.get("ip", "")), e.get("share", ""),
                            e.get("file", ""), size, res)
                else:
                    what = ", ".join(e.get("items", []))
                    vals = (fmt_ts(e["ts"]), e.get("src", ""), what, e.get("files", 0), human(e.get("bytes", 0)),
                            res, e.get("dest", ""))
                p["tree"].insert("", "end", iid=str(i), values=vals, tags=(tag,))
            n = len(items)
            p["count"].configure(text=f"{n} entr{'y' if n == 1 else 'ies'}" + ("  ·  showing latest 1000" if n > 1000 else ""))
            set_empty(p["ph"], not items)

    def clear(self, kind):
        if messagebox.askyesno(APP_NAME, f"Clear the {kind} history?\nThis can't be undone."):
            HIST.clear(kind)
            self.refresh()

    def open_folder(self):
        sel = self.panels["received"]["tree"].selection()
        if sel:
            d = self.rows["received"][int(sel[0])].get("dest")
            if d and os.path.isdir(d):
                open_path(d)

    def _tick(self):
        if self.winfo_ismapped() and HIST.version != self._seen:
            self.refresh()
        self.after(1500, self._tick)
