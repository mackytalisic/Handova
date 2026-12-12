"""
The virtual folder a share presents (standard library only).

dufs serves exactly one folder and cannot combine several or hide siblings, so Handova answers folder
listings itself and uses one read-only dufs per real folder only to send file bytes.
"""
import html
import os
import stat
from email.utils import formatdate
from urllib.parse import quote, unquote

_LINK_TAGS = (0xA000000C, 0xA0000003)            # Windows symlink, junction


def _is_link(st):
    # reparse tag check keeps OneDrive placeholders (also reparse points) visible
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


class ShareTree:
    def __init__(self, items):
        self.mounts = {}                         # virtual name -> (real folder, None = all | set of file names)
        parents = {}

        def uniq(path):
            base = os.path.basename(path.rstrip("/\\")) or os.path.splitdrive(path)[0]
            base = (base or "root").replace("/", "_").replace("\\", "_").replace(":", "")
            n, i = base, 2
            while n in self.mounts:
                n, i = f"{base} ({i})", i + 1
            return n

        for p in items:
            p = os.path.abspath(p)
            if not os.path.exists(p):
                continue                         # moved / deleted since it was added
            if os.path.isdir(p):
                self.mounts[uniq(p)] = (p, None)
            else:
                par = os.path.dirname(p)
                if par not in parents:
                    parents[par] = uniq(par)
                    self.mounts[parents[par]] = (par, set())
                self.mounts[parents[par]][1].add(os.path.basename(p))

    def roots(self):
        return list(dict.fromkeys(root for root, _ in self.mounts.values()))

    @staticmethod
    def split(url_path):
        """URL path -> list of names, or None if it tries to escape."""
        parts = [p for p in unquote(url_path.split("?")[0]).split("/") if p]
        for p in parts:
            if p in (".", "..") or "\0" in p or (os.name == "nt" and ("\\" in p or ":" in p)):
                return None
        return parts

    def resolve(self, url_path):
        """-> {"dir": bool, "st": stat | None, "root": str, "rel": [names]} or None."""
        parts = self.split(url_path)
        if parts is None:
            return None
        if not parts:
            return {"dir": True, "st": None, "root": None, "rel": []}
        mount = self.mounts.get(parts[0])
        if not mount:
            return None
        root, allowed = mount
        rel = parts[1:]
        if allowed is not None and rel and (len(rel) != 1 or rel[0] not in allowed):
            return None
        cur = root
        try:
            st = os.stat(cur)
            for name in rel:
                cur = os.path.join(cur, name)
                st = os.lstat(cur)
                if _is_link(st):
                    return None
        except (OSError, ValueError):
            return None
        isdir = stat.S_ISDIR(st.st_mode)
        if not isdir and (not rel or not stat.S_ISREG(st.st_mode)):
            return None
        return {"dir": isdir, "st": st, "root": root, "rel": rel}

    def children(self, url_path):
        """[(name, is_dir, size, mtime)] of a virtual folder, or None if it is not one."""
        node = self.resolve(url_path)
        if not node or not node["dir"]:
            return None
        parts = self.split(url_path)
        if not parts:
            out = []
            for name, (root, _) in self.mounts.items():
                try:
                    out.append((name, True, 0, os.stat(root).st_mtime))
                except OSError:
                    pass
            return out
        root, allowed = self.mounts[parts[0]]
        folder = os.path.join(root, *node["rel"])
        out = []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    isdir = stat.S_ISDIR(st.st_mode)
                    if _is_link(st) or not (isdir or stat.S_ISREG(st.st_mode)):
                        continue
                    if allowed is not None and (isdir or e.name not in allowed):
                        continue
                    try:
                        e.name.encode("utf-8")
                    except UnicodeError:
                        continue
                    out.append((e.name, isdir, 0 if isdir else st.st_size, st.st_mtime))
        except OSError:
            return None
        return out

    def propfind(self, url_path, depth="1"):
        """WebDAV multistatus body (bytes), or None when the path does not exist."""
        node = self.resolve(url_path)
        if not node:
            return None
        parts = self.split(url_path)
        base = "/" + "".join(quote(p, safe="") + "/" for p in parts)

        def item(href, isdir, size, mtime):
            kind = "<D:resourcetype><D:collection/></D:resourcetype>" if isdir else \
                f"<D:resourcetype/><D:getcontentlength>{size}</D:getcontentlength>"
            when = f"<D:getlastmodified>{formatdate(mtime, usegmt=True)}</D:getlastmodified>" if mtime else ""
            return (f"<D:response><D:href>{html.escape(href)}</D:href><D:propstat><D:prop>{kind}{when}"
                    "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

        st = node["st"]
        mtime = st.st_mtime if st else 0
        if node["dir"]:
            out = [item(base, True, 0, mtime)]
            if depth != "0":
                kids = self.children(url_path)
                if kids is None:
                    return None
                out += [item(base + quote(n, safe="") + ("/" if d else ""), d, s, m) for n, d, s, m in kids]
        else:
            out = [item(base.rstrip("/"), False, st.st_size, mtime)]
        return ('<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">'
                + "".join(out) + "</D:multistatus>").encode("utf-8")
