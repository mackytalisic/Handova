"""The History tab: sent/received transfer log, backed by fb_core's shared History store."""
from ..common import *
from ..state import HIST

# ---------------------------------------------------------------- history page
RESULT = {"complete": ("✔ Complete", "ok"), "interrupted": ("⚠ Interrupted", "warn"),
          "failed": ("✖ Failed", "bad"), "cancelled": ("Cancelled", "none")}


def fmt_ts(ts):
    """Friendly time: 'Today 14:05', 'Yesterday 09:30', else the date."""
    t = time.localtime(ts)
    day = time.strftime("%Y-%m-%d", t)
    if day == time.strftime("%Y-%m-%d"):
        return time.strftime("Today  %H:%M", t)
    if day == time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)):
        return time.strftime("Yesterday  %H:%M", t)
    return time.strftime("%Y-%m-%d  %H:%M", t)


def fmt_dur(secs):
    try:
        secs = int(round(float(secs)))
    except (TypeError, ValueError):
        return ""
    m, s_ = divmod(secs, 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h else (f"{m}m {s_:02d}s" if m else f"{s_}s")


FILTERS = (("All results", None), ("Complete", "complete"), ("Interrupted", "interrupted"),
           ("Failed", "failed"), ("Cancelled", "cancelled"))


class HistoryPage(ctk.CTkFrame):
    SPEC = {
        "sent": [("ts", "Time", 150, "w"), ("device", "Device", 190, "w"), ("share", "Share", 110, "w"),
                 ("file", "File", 270, "w"), ("size", "Size", 120, "e"), ("result", "Result", 110, "w")],
        "received": [("ts", "Time", 150, "w"), ("src", "From", 140, "w"), ("what", "What", 230, "w"),
                     ("files", "Files", 60, "e"), ("size", "Size", 90, "e"), ("took", "Took", 80, "e"),
                     ("result", "Result", 115, "w"), ("dest", "Saved to", 200, "w")],
    }

    def __init__(self, app):
        super().__init__(app.body, fg_color="transparent")
        self.app = app
        self.rows = {"sent": [], "received": []}
        self.items = {"sent": [], "received": []}
        self.panels = {}
        self._seen = -1
        page_header(self, "History", "Everything you sent and received, saved on this PC. Search, filter by result, "
                    "or double-click a download to open its folder.")
        self.kind = "sent"
        self._labels = self._seg_labels()
        # Wider, roomier switch with a padded track; each side shows how many entries it holds.
        self.seg = ctk.CTkSegmentedButton(self, values=list(self._labels.values()), command=self.switch, height=CTL_H + 8,
                                          width=300, border_width=4, font=F(13, True))
        self.seg.set(self._labels["sent"])
        self.seg.pack(anchor="w", pady=(0, 14))
        for kind in ("sent", "received"):
            self.panels[kind] = self._panel(kind)
        self.switch("Sent")
        self.after(1500, self._tick)

    def _panel(self, kind):
        box = card(self)
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=PAD, pady=(12, 4))
        button(top, "Clear history", lambda k=kind: self.clear(k), "danger", 120).pack(side="right")
        if kind == "received":
            open_btn = button(top, "Open folder", lambda: self.open_folder(), "ghost", 110, state="disabled")
            open_btn.pack(side="right", padx=8)
        else:
            open_btn = None
        search = entry(top, width=210, placeholder_text="🔍  Search…")
        search.pack(side="left")
        flt = ctk.CTkOptionMenu(top, values=[f[0] for f in FILTERS], height=CTL_H, font=F(13), width=140,
                                dynamic_resizing=False, command=lambda _v, k=kind: self.apply_filter(k))
        flt.set(FILTERS[0][0])
        flt.pack(side="left", padx=8)
        info = ctk.CTkFrame(box, fg_color="transparent")
        info.pack(fill="x", padx=PAD, pady=(0, 8))
        count = ctk.CTkLabel(info, text="", text_color=MUTED, font=F(12), anchor="w")
        count.pack(side="left")
        note = ctk.CTkLabel(info, text="", text_color=WARN, font=F(12), anchor="e")
        note.pack(side="right")
        spec = self.SPEC[kind]
        f, tree, ph = make_tree(box, [c[0] for c in spec],
                                "Nothing sent yet" if kind == "sent" else "Nothing downloaded yet",
                                show="headings", selectmode="browse")
        for c, t, w, a in spec:
            tree.heading(c, text=t, anchor=a)
            tree.column(c, width=w, anchor=a, stretch=(c in ("file", "what")))
        for tag, col in (("ok", TEXT), ("warn", WARN), ("bad", BAD), ("none", MUTED)):
            tree.tag_configure(tag, foreground=col)
        f.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))
        search.bind("<KeyRelease>", lambda _e, k=kind: self.apply_filter(k))
        tree.bind("<<TreeviewSelect>>", lambda _e, k=kind: self._selected(k))
        if kind == "received":
            tree.bind("<Double-1>", lambda _e: self.open_folder())
            tree.bind("<Return>", lambda _e: self.open_folder())
        return {"box": box, "tree": tree, "ph": ph, "count": count, "note": note, "search": search,
                "filter": flt, "open": open_btn}

    def _seg_labels(self):
        out = {}
        for kind, name in (("sent", "Sent"), ("received", "Received")):
            n = len(self.items[kind])
            out[kind] = f"{name}  ·  {n}" if n else name
        return out

    def switch(self, v):
        self.kind = v.split()[0].lower()
        for p in self.panels.values():
            p["box"].pack_forget()
        self.panels[self.kind]["box"].pack(fill="both", expand=True)

    def refresh(self):
        self._seen = HIST.version
        for kind in ("sent", "received"):
            self.items[kind] = HIST.items(kind)
            self.apply_filter(kind)
        labels = self._seg_labels()
        if labels != self._labels:                      # keep the counts on the switch current
            self._labels = labels
            self.seg.configure(values=list(labels.values()))
            self.seg.set(labels[self.kind])

    @staticmethod
    def _values(kind, e):
        res, tag = RESULT.get(e.get("status"), ("", "none"))
        if kind == "sent":
            size = human(e.get("bytes", 0))
            if e.get("status") == "interrupted" and e.get("size"):
                size += f" / {human(e['size'])}"
            return (fmt_ts(e["ts"]), e.get("device", e.get("ip", "")), e.get("share", ""),
                    e.get("file", ""), size, res), tag
        what = ", ".join(e.get("items", []))
        return (fmt_ts(e["ts"]), e.get("src", ""), what, e.get("files", 0), human(e.get("bytes", 0)),
                fmt_dur(e.get("secs")), res, e.get("dest", "")), tag

    def apply_filter(self, kind):
        p, items = self.panels[kind], self.items[kind]
        q = p["search"].get().strip().lower()
        want = dict(FILTERS).get(p["filter"].get())
        keep_ts = None
        sel = p["tree"].selection()
        if sel and int(sel[0]) < len(self.rows[kind]):
            keep_ts = self.rows[kind][int(sel[0])].get("ts")
        shown = []
        for e in items[:1000]:
            if want and e.get("status") != want:
                continue
            vals, _ = self._values(kind, e)
            if q and q not in " ".join(str(v) for v in vals).lower():
                continue
            shown.append(e)
        self.rows[kind] = shown
        p["tree"].delete(*p["tree"].get_children())
        for i, e in enumerate(shown):
            vals, tag = self._values(kind, e)
            p["tree"].insert("", "end", iid=str(i), values=vals, tags=(tag,))
            if keep_ts is not None and e.get("ts") == keep_ts:
                p["tree"].selection_set(str(i))
        n, filtered = len(items), bool(q or want)
        total = sum(max(int(e.get("bytes", 0) or 0), 0) for e in shown)
        verb = "sent" if kind == "sent" else "received"
        text = (f"{len(shown)} of {n} entries" if filtered else f"{n} entr{'y' if n == 1 else 'ies'}")
        if n > 1000 and not filtered:
            text += "  ·  showing latest 1000"
        if shown:
            text += f"  ·  {human(total)} {verb}"
        p["count"].configure(text=text)
        set_empty(p["ph"], not shown)
        if items and not shown:
            p["ph"].configure(text="No entries match your search or filter")
        elif not items:
            p["ph"].configure(text="Nothing sent yet" if kind == "sent" else "Nothing downloaded yet")
        self._selected(kind)

    def _selected(self, kind):
        if kind != "received":
            return
        p = self.panels[kind]
        sel = p["tree"].selection()
        p["note"].configure(text="")
        p["open"].configure(state="normal" if sel or p["tree"].get_children() else "disabled")

    def clear(self, kind):
        if messagebox.askyesno(APP_NAME, f"Clear the {kind} history?\nThis can't be undone."):
            HIST.clear(kind)
            self.refresh()

    def open_folder(self, event=None):
        p = self.panels["received"]
        sel = p["tree"].selection()
        if not sel:
            rows = p["tree"].get_children()
            if not rows:
                return p["note"].configure(text="No downloads match the current filter.", text_color=WARN)
            sel = (rows[0],)  # HIST.items() is newest first; open the latest visible destination by default.
            p["tree"].selection_set(sel[0])
        d = self.rows["received"][int(sel[0])].get("dest")
        ok, why = open_folder(d)
        if ok:
            p["note"].configure(text="")
        else:
            p["note"].configure(text="✖  " + why.splitlines()[0], text_color=BAD)

    def _tick(self):
        if self.winfo_ismapped() and HIST.version != self._seen:
            self.refresh()
        self.after(1500, self._tick)
