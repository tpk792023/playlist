# -*- coding: utf-8 -*-
"""
Chuyển file M3U sang JSON playlist (cấu trúc providers -> groups -> channels -> streams).

Cách dùng:
    python m3u2json.py danhsach.m3u
    python m3u2json.py danhsach.m3u -o baigiang.json
    python m3u2json.py https://.../danhsach.m3u -o baigiang.json --ten "Bài giảng KHTN"

    python m3u2json.py -c cau-hinh.txt          (đọc mọi thiết lập từ file cấu hình)

- Đầu vào có thể là file trên máy hoặc link http(s).
- YOUTUBE = Tên nhóm | @kenh | số video : tự lấy video mới nhất của kênh qua RSS công khai của YouTube.
- Kênh cùng tên trong cùng nhóm được gộp lại, mỗi link thành một "Server".
- Đọc được: tvg-id, tvg-logo, group-title, #EXTVLCOPT:http-user-agent / http-referrer / http-origin, #EXTGRP.
"""
import argparse
import json
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime

ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
# Ảnh dùng khi kênh không có logo (một số app không hiện kênh có ảnh trống)
LOGO_MAC_DINH = "https://www.youtube.com/img/desktop/yt_1200.png"


def slug(text):
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.replace("đ", "d").replace("Đ", "D").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "muc"


YT_NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
         "media": "http://search.yahoo.com/mrss/"}


def youtube_channel_id(kenh):
    """Nhận @tenkenh, link kênh hoặc mã UC... và trả về mã kênh UC..."""
    kenh = kenh.strip()
    if re.fullmatch(r"UC[\w-]{22}", kenh):
        return kenh
    m = re.search(r"/channel/(UC[\w-]{22})", kenh)
    if m:
        return m.group(1)
    handle = kenh if kenh.startswith("@") else "@" + kenh.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    req = urllib.request.Request("https://www.youtube.com/" + handle,
                                 headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", errors="replace")
    m = re.search(r'"externalId":"(UC[\w-]{22})"', html) or re.search(r'"channelId":"(UC[\w-]{22})"', html)
    if not m:
        raise ValueError(f"không tìm thấy kênh {handle}")
    return m.group(1)


def youtube_items(dong):
    """Dòng cấu hình:  Tên nhóm | @kenh | số video  ->  danh sách mục như parse_m3u."""
    import xml.etree.ElementTree as ET
    parts = [p.strip() for p in dong.split("|")]
    if len(parts) < 2:
        raise ValueError("cần ghi dạng: Tên nhóm | @kenh | số video")
    nhom, kenh = parts[0], parts[1]
    so = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 5
    cid = youtube_channel_id(kenh)
    req = urllib.request.Request("https://www.youtube.com/feeds/videos.xml?channel_id=" + cid,
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET.fromstring(r.read())
    items = []
    for e in root.findall("a:entry", YT_NS)[:so]:
        vid = e.find("yt:videoId", YT_NS).text
        items.append({
            "name": (e.find("a:title", YT_NS).text or vid).strip(),
            "logo": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "group": nhom,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "headers": {},
        })
    return items


def read_source(src):
    if re.match(r"^https?://", src, re.I):
        req = urllib.request.Request(src, headers={"User-Agent": "m3u2json/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    else:
        with open(src, "rb") as f:
            raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_m3u(text):
    """Trả về danh sách mục: {name, logo, group, url, headers}."""
    items = []
    cur = None
    pending_headers = {}
    pending_group = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("#EXTM3U"):
            continue
        if line.upper().startswith("#EXTINF"):
            head, _, name = line.partition(",")
            attrs = dict(ATTR_RE.findall(head))
            cur = {
                "name": name.strip() or attrs.get("tvg-name", "").strip() or "Không tên",
                "logo": attrs.get("tvg-logo", "").strip(),
                "group": attrs.get("group-title", "").strip(),
                "headers": dict(pending_headers),
            }
            if pending_group and not cur["group"]:
                cur["group"] = pending_group
            pending_headers = {}
            continue
        if line.upper().startswith("#EXTGRP:"):
            g = line.split(":", 1)[1].strip()
            if cur is not None and not cur["group"]:
                cur["group"] = g
            else:
                pending_group = g
            continue
        if line.upper().startswith("#EXTVLCOPT:"):
            opt = line.split(":", 1)[1]
            key, _, val = opt.partition("=")
            key = key.strip().lower()
            mapping = {"http-user-agent": "User-Agent", "http-referrer": "Referer",
                       "http-referer": "Referer", "http-origin": "Origin"}
            if key in mapping and val.strip():
                target = cur["headers"] if cur is not None else pending_headers
                target[mapping[key]] = val.strip()
            continue
        if line.startswith("#"):
            continue  # các dòng chú thích khác (#KODIPROP, ...) bỏ qua
        # Dòng link
        if cur is None:
            cur = {"name": line.rsplit("/", 1)[-1] or "Không tên", "logo": "", "group": "", "headers": dict(pending_headers)}
            pending_headers = {}
        cur["url"] = line
        if not cur["group"]:
            cur["group"] = "Khác"
        items.append(cur)
        cur = None
        pending_group = None
    return items


def build_json(items, list_name, provider_name, source_url, live, grid):
    pid = slug(provider_name)
    groups_order = []
    groups = {}
    for it in items:
        g = it["group"]
        if g not in groups:
            groups[g] = {}
            groups_order.append(g)
        ch = groups[g].setdefault(it["name"], {"logo": it["logo"], "streams": []})
        if not ch["logo"] and it["logo"]:
            ch["logo"] = it["logo"]
        ch["streams"].append(it)

    out_groups = []
    counter = 0
    for gi, gname in enumerate(groups_order):
        channels = []
        for cname, ch in groups[gname].items():
            counter += 1
            cid = f"{pid}-{counter}"
            # Video YouTube thường (watch?v=, youtu.be) không phải phát trực tiếp
            ch_live = live and not all(
                re.search(r"youtube\.com/watch|youtu\.be/|youtube\.com/shorts", s["url"], re.I)
                for s in ch["streams"])
            streams = []
            for si, s in enumerate(ch["streams"]):
                remote = {"url": s["url"]}
                if s["headers"]:
                    remote["headers"] = s["headers"]
                streams.append({
                    "id": f"{cid}-stream-{si}",
                    "name": ("Trực Tiếp" if ch_live else "Xem") if si == 0 else f"Server {si + 1}",
                    "remote_data": remote,
                })
            # Giữ đủ các trường và đúng thứ tự như file mẫu, vì có app bỏ qua kênh thiếu trường
            logo = ch["logo"] or LOGO_MAC_DINH
            channel = {
                "id": cid,
                "name": cname,
                "subtitle": gname,
                "is_live": ch_live,
                "sport": gname,
                "home_logo": logo,
                "away_logo": "",
                "image": {"url": logo, "height": 480, "width": 640,
                          "display": "cover", "shape": "square"},
                "type": "single",
                "display": "thumbnail-only",
                "labels": [{"position": "top-left", "text": "Live",
                            "color": "#EF4444", "text_color": "#FFFFFF"}] if ch_live else [],
                "sources": [{
                    "id": f"{cid}-source",
                    "name": provider_name,
                    "contents": [{"id": f"{cid}-content", "name": cname, "streams": streams}],
                }],
            }
            channels.append(channel)
        out_groups.append({"id": f"{pid}-group-{gi}", "name": gname,
                           "display": "vertical", "grid_number": grid, "channels": channels})

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    provider = {"id": pid, "name": provider_name, "url": source_url or "https://www.youtube.com/",
                "generated_at": now, "crawl_status": "ok", "groups": out_groups}
    return {
        "id": slug(list_name),
        "name": list_name,
        "generated_at": now,
        "groups": [],
        "providers": [provider],
    }




def bo_dau(text):
    """Bỏ dấu, chữ thường: để so khớp từ khoá không phân biệt hoa/thường/dấu."""
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return text.replace("đ", "d").replace("Đ", "D").lower()


def khop(item, tu_khoa):
    noi_dung = bo_dau(item["group"] + " " + item["name"])
    return any(bo_dau(k) in noi_dung for k in tu_khoa)


def doc_cau_hinh(path):
    """Đọc file cấu hình dạng  KHOA = giá trị  (mỗi dòng một mục, # là chú thích)."""
    ch = {"TEN": [], "MUC": [], "NGUON": [], "YOUTUBE": [], "BO": [], "GIU": [], "DOITEN": [],
          "RA": [], "VIDEO": [], "COT": [], "_THUTU": []}
    with open(path, encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip().upper(), v.strip()
            if k in ch and v:
                ch[k].append(v)
                if k in ("NGUON", "YOUTUBE"):
                    ch["_THUTU"].append((k, v))  # giữ đúng thứ tự Thầy viết
    return ch


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Chuyển một hoặc nhiều M3U sang JSON playlist")
    ap.add_argument("nguon", nargs="*", help="Các file .m3u hoặc link http(s), ghép lại với nhau")
    ap.add_argument("-c", "--cauhinh", help="Đọc thiết lập từ file cấu hình (vd: cau-hinh.txt)")
    ap.add_argument("-o", "--out", help="Tên file JSON xuất ra (mặc định playlist.json)")
    ap.add_argument("--ten", help="Tên danh sách hiện trong app")
    ap.add_argument("--muc", help="Tên mục lớn (provider)")
    ap.add_argument("--bo", action="append", default=[], help="Bỏ nhóm/kênh có chứa chữ này (dùng nhiều lần được)")
    ap.add_argument("--giu", action="append", default=[], help="Chỉ giữ nhóm/kênh có chứa chữ này")
    ap.add_argument("--video", action="store_true", help="Là video thường (không gắn nhãn Live)")
    ap.add_argument("--cot", type=int, help="Số cột hiển thị mỗi nhóm (mặc định 2)")
    ap.add_argument("--youtube", action="append", default=[],
                    help='Lấy video mới nhất của kênh YouTube: "Tên nhóm | @kenh | số video"')
    a = ap.parse_args()

    cfg = doc_cau_hinh(a.cauhinh) if a.cauhinh else {}
    get1 = lambda k, d: (cfg.get(k) or [d])[-1]
    if a.nguon or a.youtube:  # nguồn ghi trên dòng lệnh thay cho nguồn trong file cấu hình
        nguon = [("NGUON", x) for x in a.nguon] + [("YOUTUBE", x) for x in a.youtube]
    else:
        nguon = cfg.get("_THUTU", [])
    ten = a.ten or get1("TEN", "Danh sách của Thầy")
    muc = a.muc or get1("MUC", "Kênh")
    out = a.out or get1("RA", "playlist.json")
    bo = a.bo + cfg.get("BO", [])
    giu = a.giu + cfg.get("GIU", [])
    video = a.video or get1("VIDEO", "khong").lower() in ("co", "có", "1", "yes")
    cot = a.cot or int(get1("COT", "2"))
    doi_ten = {}
    for d in cfg.get("DOITEN", []):  # DOITEN = tên nhóm cũ -> tên nhóm mới
        if "->" in d:
            cu, moi = (x.strip() for x in d.split("->", 1))
            doi_ten[bo_dau(cu)] = moi

    if not nguon:
        print("Chưa có nguồn nào. Thầy ghi NGUON = ... hoặc YOUTUBE = ... trong file cấu hình, hoặc kéo file .m3u vào.")
        sys.exit(1)

    items, loi = [], 0
    for loai, src in nguon:
        try:
            got = youtube_items(src) if loai == "YOUTUBE" else parse_m3u(read_source(src))
        except Exception as e:  # nguồn hỏng thì bỏ qua, chạy tiếp các nguồn khác
            print(f"  ! Không đọc được {src}: {e}")
            loi += 1
            continue
        print(f"  + {src}: {len(got)} {'video' if loai == 'YOUTUBE' else 'link'}")
        items.extend(got)

    for it in items:
        moi = doi_ten.get(bo_dau(it["group"]))
        if moi:
            it["group"] = moi

    tong = len(items)
    if giu:
        items = [it for it in items if khop(it, giu)]
    if bo:
        items = [it for it in items if not khop(it, bo)]
    if tong != len(items):
        print(f"  Đã lọc bỏ {tong - len(items)} link theo từ khoá.")
    if not items:
        if tong == 0:
            print("Không lấy được link nào từ các nguồn. Thầy kiểm tra lại tên kênh, file hoặc mạng.")
        else:
            print("Không còn link nào sau khi lọc. Thầy kiểm tra lại từ khoá BO/GIU.")
        sys.exit(1)

    src_url = nguon[0][1] if len(nguon) == 1 and nguon[0][0] == "NGUON" and re.match(r"^https?://", nguon[0][1], re.I) else ""
    data = build_json(items, ten, muc, src_url, live=not video, grid=cot)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    groups = data["providers"][0]["groups"]
    n_ch = sum(len(g["channels"]) for g in groups)
    print(f"Xong: {len(items)} link -> {n_ch} kênh trong {len(groups)} nhóm.")
    for g in groups:
        print(f"  - {g['name']}: {len(g['channels'])} kênh")
    print(f"Đã lưu: {out}")
    if loi:
        print(f"Lưu ý: {loi} nguồn không đọc được (xem dấu ! ở trên).")


if __name__ == "__main__":
    main()
