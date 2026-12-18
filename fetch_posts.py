#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_posts.py — en CSV-rad per Facebook-inlägg publicerat under en kalendermånad,
med nedskalade bilder (ingen video) för utvalda sidor.

Körs lämpligen den 8:e varje månad, så att inlägg från månadens sista dagar hunnit
få minst sju dagars livslängd. Alla värden är livstidsvärden vid Read_At.

Återanvänder config, api_get, list_fb_pages och AppendCsv från fetch_viewers.py.

Utdata:
  <OUTPUT_ROOT>/Facebook/posts/<YYYY>/FB_posts_<YYYY>_<MM>.csv
  <OUTPUT_ROOT>/Facebook/posts/<YYYY>/images/<YYYY_MM>/<PostID>_<n>.webp
"""

import argparse
import io
import logging
import os
import sys
import time
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

import fetch_viewers as fv

logger = fv.logger
STHLM = ZoneInfo("Europe/Stockholm")

IMG_MAX_SIDE = 512
IMG_QUALITY = 75

# Bilder hämtas endast för dessa sidor (de 25 lokala kanalkontona + Ekot).
# Nyckel = sid-ID (namn kan ändras). Övriga sidor får rader men ingen bild.
IMAGE_PAGE_IDS = {
    "278437710183": "P4 Blekinge",
    "139233259459139": "P4 Dalarna",
    "366076305584": "P4 Gotland",
    "180274803510": "P4 Gävleborg",
    "203980793528": "P4 Göteborg",
    "389256321141398": "P4 Halland",
    "153027428100654": "P4 Jämtland",
    "164331643514": "P4 Jönköping",
    "201491826288": "P4 Kalmar",
    "73955082738": "P4 Kristianstad",
    "463634550319238": "P4 Kronoberg",
    "184974592076": "P4 Malmöhus",
    "179806478719870": "P4 Norrbotten",
    "174123398422": "P4 Sjuhärad",
    "166447863943": "P4 Skaraborg",
    "302044469838727": "P4 Stockholm",
    "192731292251": "P4 Sörmland",
    "180379287423": "P4 Uppland",
    "207905565931679": "P4 Värmland",
    "514988961867964": "P4 Väst",
    "177887812285297": "P4 Västerbotten",
    "108890557329": "P4 Västernorrland",
    "296637420037": "P4 Västmanland",
    "188449786530": "P4 Örebro",
    "49709098596": "P4 Östergötland",
    "193765033970603": "Ekot (Nyheter från Sveriges Radio Ekot)",
}

POST_FIELDS = (
    "id,created_time,permalink_url,message,status_type,promotion_status,shares,"
    "attachments{media_type,type,title,unshimmed_url,media{image{src}},"
    "subattachments{media_type,media{image{src}}}},"
    "comments.filter(stream).summary(true).limit(0),"
    "insights.metric(post_media_view,post_total_media_view_unique,post_clicks,"
    "post_clicks_by_type,post_reactions_by_type_total).period(lifetime).as(ins),"
    "insights.metric(post_media_view).period(lifetime)"
    ".breakdown(is_from_followers).as(split)"
)

FIELDS = [
    "Page", "Page ID", "Post ID", "Created", "Permalink", "Message", "Status_Type",
    "Media_Type", "Link_URL", "Link_Title", "Promotion_Status", "Image_Files",
    "Media_Views", "Unique_Viewers", "Media_Views_Followers", "Media_Views_Non_Followers",
    "Media_Views_Followers_Pct", "Clicks", "Clicks_Link", "Clicks_Photo", "Clicks_Other",
    "Reactions_Total", "Reactions_Like", "Reactions_Love", "Reactions_Haha", "Reactions_Wow",
    "Reactions_Sad", "Reactions_Angry", "Comments", "Shares", "Interactions_Calc",
    "Read_At", "Status", "Comment",
]


def setup_logging(debug=False):
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    os.makedirs("logs", exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    fh = logging.FileHandler(os.path.join("logs", f"posts_{stamp}.log"), encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.handlers.clear()
    logger.addHandler(fh)
    logger.addHandler(sh)


def month_range(year, month):
    since = datetime(year, month, 1, tzinfo=STHLM)
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    until = datetime(ny, nm, 1, tzinfo=STHLM)
    return int(since.timestamp()), int(until.timestamp())


def fetch_page_posts(api_version, page, since, until, limit):
    base = fv.GRAPH_BASE_TMPL.format(ver=api_version)
    url = f"{base}/{page.page_id}/published_posts"
    params = {"since": since, "until": until, "limit": limit, "fields": POST_FIELDS}
    posts = []
    while True:
        data = fv.api_get(url, params, token=page.token)
        posts.extend(data.get("data", []))
        nxt = data.get("paging", {}).get("next")
        if not nxt:
            break
        url, params = fv._unpack_next_url(nxt)
    return posts


def _ins_values(post, key):
    out = {}
    for item in (post.get(key) or {}).get("data", []):
        out[item.get("name")] = item.get("values") or []
    return out


def _first_val(ins, name):
    vals = ins.get(name)
    return vals[0].get("value") if vals else None


def _to_int(v):
    return int(v) if isinstance(v, (int, float)) else None


def image_urls(post):
    """Bild-URL:er (ingen video). Endast första bilagan beaktas."""
    atts = (post.get("attachments") or {}).get("data") or []
    if not atts:
        return []
    att = atts[0]
    if att.get("media_type") == "video":
        return []
    subs = (att.get("subattachments") or {}).get("data") or []
    if subs:
        urls = []
        for s in subs:
            if s.get("media_type") == "video":
                continue
            src = ((s.get("media") or {}).get("image") or {}).get("src")
            if src:
                urls.append(src)
        return urls
    src = ((att.get("media") or {}).get("image") or {}).get("src")
    return [src] if src else []


def save_image(url, path):
    """Hämta, skala (längsta sida 512, aldrig uppskalning), spara som WebP. Hoppar om filen finns."""
    if os.path.exists(path):
        return
    from PIL import Image
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    im = Image.open(io.BytesIO(r.content))
    im.load()
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "transparency" in im.info else "RGB")
    w, h = im.size
    scale = IMG_MAX_SIDE / max(w, h)
    if scale < 1:
        im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    im.save(tmp, "WEBP", quality=IMG_QUALITY)
    os.replace(tmp, path)


def build_row(page, post, read_at):
    notes = []
    ins = _ins_values(post, "ins")
    split = _ins_values(post, "split")

    created = ""
    if post.get("created_time"):
        dt = datetime.strptime(post["created_time"], "%Y-%m-%dT%H:%M:%S%z")
        created = dt.astimezone(STHLM).isoformat(timespec="seconds")

    atts = (post.get("attachments") or {}).get("data") or []
    att = atts[0] if atts else {}
    media_type = att.get("media_type", "") or ""
    is_link = media_type == "link"

    row = {
        "Page": page.name, "Page ID": page.page_id, "Post ID": post.get("id", ""),
        "Created": created, "Permalink": post.get("permalink_url", ""),
        "Message": post.get("message", ""), "Status_Type": post.get("status_type", ""),
        "Media_Type": media_type,
        "Link_URL": att.get("unshimmed_url", "") if is_link else "",
        "Link_Title": att.get("title", "") if is_link else "",
        "Promotion_Status": post.get("promotion_status", ""), "Image_Files": "",
        "Read_At": read_at,
    }

    if not ins:
        notes.append("insights saknas")
    row["Media_Views"] = _to_int(_first_val(ins, "post_media_view"))
    row["Unique_Viewers"] = _to_int(_first_val(ins, "post_total_media_view_unique"))
    row["Clicks"] = _to_int(_first_val(ins, "post_clicks"))
    for k in ("Media_Views", "Unique_Viewers", "Clicks"):
        if row[k] is None:
            row[k] = ""
            if ins:
                notes.append(f"{k} saknas")

    f = nf = None
    for v in split.get("post_media_view", []):
        flag = str(v.get("is_from_followers"))
        if flag in ("1", "True", "true"):
            f = v.get("value")
        elif flag in ("0", "False", "false"):
            nf = v.get("value")
    row["Media_Views_Followers"] = f if f is not None else ""
    row["Media_Views_Non_Followers"] = nf if nf is not None else ""
    if f is not None and nf is not None and (f + nf) > 0:
        row["Media_Views_Followers_Pct"] = round(100 * f / (f + nf), 1)
    else:
        row["Media_Views_Followers_Pct"] = ""
        notes.append("följaruppdelning saknas")

    cbt = _first_val(ins, "post_clicks_by_type")
    if isinstance(cbt, dict):
        row["Clicks_Link"] = cbt.get("link clicks", 0)
        row["Clicks_Photo"] = cbt.get("photo view", 0)
        row["Clicks_Other"] = cbt.get("other clicks", 0)
    else:
        row["Clicks_Link"] = row["Clicks_Photo"] = row["Clicks_Other"] = ""
        if ins:
            notes.append("klick per typ saknas")

    rx = _first_val(ins, "post_reactions_by_type_total")
    if isinstance(rx, dict):
        row["Reactions_Total"] = sum(v for v in rx.values() if isinstance(v, (int, float)))
        row["Reactions_Like"] = rx.get("like", 0)
        row["Reactions_Love"] = rx.get("love", 0)
        row["Reactions_Haha"] = rx.get("haha", 0)
        row["Reactions_Wow"] = rx.get("wow", 0)
        row["Reactions_Sad"] = rx.get("sorry", 0)
        row["Reactions_Angry"] = rx.get("anger", 0)
    else:
        for k in ("Total", "Like", "Love", "Haha", "Wow", "Sad", "Angry"):
            row[f"Reactions_{k}"] = ""
        if ins:
            notes.append("reaktioner saknas")

    comments = (post.get("comments") or {}).get("summary", {}).get("total_count")
    row["Comments"] = comments if comments is not None else ""
    if comments is None:
        notes.append("kommentarer saknas")
    row["Shares"] = (post.get("shares") or {}).get("count", 0)

    if row["Reactions_Total"] != "" and row["Comments"] != "":
        row["Interactions_Calc"] = row["Reactions_Total"] + row["Comments"] + row["Shares"]
    else:
        row["Interactions_Calc"] = ""

    row["Status"] = "PARTIAL" if notes else "OK"
    row["Comment"] = "; ".join(notes)
    return row


def run_posts(api_version, year, month, page_filter, with_images):
    root = os.path.join(fv.OUTPUT_ROOT, "Facebook", "posts", f"{year}")
    csv_path = os.path.join(root, f"FB_posts_{year}_{month:02d}.csv")
    since, until = month_range(year, month)

    pages = fv.list_fb_pages(api_version)
    if page_filter:
        pages = [p for p in pages if page_filter.lower() in p.name.lower()]
        logger.info(f"--page '{page_filter}': {len(pages)} sidor matchar.")

    out = fv.AppendCsv(csv_path, FIELDS)
    failed, partial, img_ok, img_fail = [], 0, 0, 0
    try:
        for i, page in enumerate(pages, 1):
            posts = None
            for limit in (50, 25):
                try:
                    posts = fetch_page_posts(api_version, page, since, until, limit)
                    break
                except fv.ApiError as e:
                    logger.warning(f"[{page.name}] fel med limit={limit}: {e}")
                    if "Token ogiltig" in str(e):
                        break
            if posts is None:
                failed.append(page.name)
                logger.error(f"[{page.name}] inga rader skrivna (sidan misslyckades).")
                continue

            want_images = with_images and page.page_id in IMAGE_PAGE_IDS
            for post in posts:
                read_at = datetime.now(STHLM).isoformat(timespec="seconds")
                row = build_row(page, post, read_at)
                notes = [row["Comment"]] if row["Comment"] else []
                if want_images:
                    files, fails = [], 0
                    for n, url in enumerate(image_urls(post), 1):
                        rel_path = os.path.join("images", f"{year}_{month:02d}",
                                                f"{post['id']}_{n}.webp")
                        try:
                            save_image(url, os.path.join(root, rel_path))
                            files.append(rel_path.replace(os.sep, "/"))
                            img_ok += 1
                        except Exception as e:
                            fails += 1
                            img_fail += 1
                            logger.warning(f"[{page.name}] bild {post['id']}_{n}: {e}")
                    row["Image_Files"] = ";".join(files)
                    if fails:
                        notes.append(f"{fails} bild(er) kunde inte hämtas")
                        row["Status"] = "PARTIAL"
                row["Comment"] = "; ".join(notes)
                if row["Status"] != "OK":
                    partial += 1
                fv._safe_write(out, row)
            logger.info(f"[{page.name}] ({i}/{len(pages)}) {len(posts)} inlägg.")
    finally:
        out.close()
    logger.info(f"Sparad till {csv_path}: {out.count} rader, {partial} PARTIAL, "
                f"{img_ok} bilder ({img_fail} misslyckade), {len(failed)} sidor misslyckade"
                + (f": {', '.join(failed)}" if failed else "."))


def build_parser():
    p = argparse.ArgumentParser(
        description="En CSV-rad per Facebook-inlägg publicerat under en månad, plus bilder.")
    p.add_argument("--year-month", dest="year_month", help="Målmånad YYYY-MM (annars senast avslutade).")
    p.add_argument("--page", help="Filtrera sidor på delsträng i namnet (för test).")
    p.add_argument("--output-dir", dest="output_dir", help="Override av output-rot.")
    p.add_argument("--no-images", dest="no_images", action="store_true", help="Hämta inga bilder.")
    p.add_argument("--api-version", dest="api_version", help="Override av Graph API-version.")
    p.add_argument("--debug", action="store_true", help="Debug-loggning.")
    return p


def main():
    args = build_parser().parse_args()
    setup_logging(args.debug)
    if not fv.ACCESS_TOKEN:
        logger.error("ACCESS_TOKEN saknas/tom i config.py — avbryter.")
        sys.exit(1)
    if args.output_dir:
        fv.OUTPUT_ROOT = args.output_dir
    api_version = fv._api_version(args.api_version)
    if args.year_month:
        y, m = map(int, args.year_month.split("-"))
    else:
        y, m = fv.last_complete_month()
    logger.info(f"Inlägg {y}-{m:02d}, API {api_version}, OUTPUT_ROOT={fv.OUTPUT_ROOT}")
    fv.check_token_expiry()
    t0 = time.time()
    run_posts(api_version, y, m, args.page, not args.no_images)
    logger.info(f"Klar på {time.time() - t0:.0f}s.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.warning("Avbruten av användare.")
        sys.exit(130)
    except Exception:
        logger.error("Oväntat fel:\n" + traceback.format_exc())
        sys.exit(1)
