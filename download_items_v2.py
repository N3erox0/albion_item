"""
Albion Online 装备数据 + 图片 下载脚本 v2
==========================================
数据源：https://raw.githubusercontent.com/broderickhyman/ao-bin-dumps/master/formatted/items.json
图片源：https://render.albiononline.com/v1/item/{UniqueName}.png

使用方法：
    python3 download_items_v2.py              # 只下载 JSON 数据
    python3 download_items_v2.py --images     # 同时下载图片（所有装备）
    python3 download_items_v2.py --images --min-tier 4   # 只下T4+图片
"""

import json
import os
import sys
import argparse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed

ITEMS_JSON_URL = "https://raw.githubusercontent.com/broderickhyman/ao-bin-dumps/master/formatted/items.json"
RENDER_URL     = "https://render.albiononline.com/v1/item/{name}.png?size=217"
OUT_DIR        = os.path.join(os.path.dirname(os.path.abspath(__file__)), "albion_items")
IMG_DIR        = os.path.join(OUT_DIR, "images")

# 装备关键词（UniqueName 含以下任意词才算装备）
EQUIP_KW = [
    "_HEAD_", "_ARMOR_", "_SHOES_", "_CAPE", "_BAG",
    "_MAIN_", "_OFF_", "_2H_",
    "_TRINKET_", "_MOUNT",
    "PLATE_SET", "LEATHER_SET", "CLOTH_SET",
    "HELLION", "MERCENARY", "ROYAL", "STALKER", "SOLDIER",
    "KNIGHT", "CULTIST", "DRUID", "HUNTER", "MAGE", "GUARDIAN",
    "SWORD", "AXE", "HAMMER", "SPEAR", "DAGGER",
    "CROSSBOW", "BOW",
    "STAFF", "ARCANE", "CURSED", "FIRE", "FROST", "HOLY", "NATURE",
    "SHIELD", "TORCH", "TOTEM", "ORB", "BOOK",
    "QUARTERSTAFF",
]

def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "albion-downloader/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def is_equip(name):
    n = name.upper()
    return any(k in n for k in EQUIP_KW)

def get_tier(name):
    if len(name) >= 2 and name[0] == "T" and name[1].isdigit():
        return int(name[1])
    return 0

def download_image(args):
    name, path = args
    if os.path.exists(path) and os.path.getsize(path) > 200:
        return name, "skip"
    try:
        data = fetch(RENDER_URL.format(name=name), timeout=15)
        if len(data) > 200:
            with open(path, "wb") as f:
                f.write(data)
            return name, "ok"
        return name, "empty"
    except urllib.error.HTTPError as e:
        return name, f"HTTP {e.code}"
    except Exception as e:
        return name, f"err:{e}"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images",    action="store_true", help="同时下载装备图片")
    ap.add_argument("--min-tier",  type=int, default=0, help="最低等级，0=全部")
    ap.add_argument("--workers",   type=int, default=8, help="并发线程数")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)

    # ── 1. 下载 items.json ──────────────────────────────────────
    print("正在从 ao-bin-dumps 下载物品数据...")
    try:
        raw = json.loads(fetch(ITEMS_JSON_URL))
        print(f"  原始数据共 {len(raw)} 条")
    except Exception as e:
        print(f"  失败：{e}")
        sys.exit(1)

    # ── 2. 过滤 + 整理 ──────────────────────────────────────────
    items = []
    for r in raw:
        name = r.get("UniqueName", "")
        if not name:
            continue
        if not is_equip(name):
            continue
        tier = get_tier(name)
        if args.min_tier > 0 and tier < args.min_tier:
            continue
        lnames = r.get("LocalizedNames") or {}
        items.append({
            "uniqueName": name,
            "zhName":     lnames.get("ZH-CN") or lnames.get("ZH-TW") or "",
            "enName":     lnames.get("EN-US") or "",
            "tier":       tier,
            "imageUrl":   RENDER_URL.format(name=name),
        })

    print(f"  过滤后保留装备：{len(items)} 件")

    # ── 3. 保存 JSON ────────────────────────────────────────────
    data_path = os.path.join(OUT_DIR, "items_data.json")
    with open(data_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"  已保存：{data_path}")

    # UniqueName → 中文名 快查表
    name_map = {i["uniqueName"]: i["zhName"] or i["enName"] for i in items}
    map_path = os.path.join(OUT_DIR, "name_map.json")
    with open(map_path, "w", encoding="utf-8") as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"  已保存：{map_path}")

    # ── 4. 下载图片 ─────────────────────────────────────────────
    if args.images:
        os.makedirs(IMG_DIR, exist_ok=True)
        total = len(items)
        print(f"\n开始下载 {total} 张图片（{args.workers} 线程）...")

        tasks = [(i["uniqueName"], os.path.join(IMG_DIR, i["uniqueName"] + ".png")) for i in items]
        done = ok = skip = fail = 0

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for name, status in ex.map(download_image, tasks):
                done += 1
                if status == "skip":   skip += 1
                elif status == "ok":   ok += 1
                else:                  fail += 1
                if done % 200 == 0 or done == total:
                    print(f"  {done}/{total}  新下载:{ok}  跳过:{skip}  失败:{fail}")

        print(f"\n图片下载完成 → {IMG_DIR}")

    # ── 5. 生成 HTML 预览 ────────────────────────────────────────
    html_path = os.path.join(OUT_DIR, "preview.html")
    cards = ""
    for i in items:
        zh = i["zhName"] or i["enName"]
        cards += (
            f'<div class="c" title="{i["uniqueName"]}">'
            f'<img src="{i["imageUrl"]}" loading="lazy">'
            f'<div class="zh">{zh}</div>'
            f'<div class="uid">{i["uniqueName"]}</div>'
            f'</div>'
        )
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head>
<meta charset="UTF-8"><title>Albion 装备图鉴</title>
<style>
body{{background:#1a1a2e;color:#eee;font-family:'Microsoft YaHei',sans-serif;padding:16px}}
h1{{text-align:center;color:#e2b96e}}
#s{{display:block;margin:0 auto 16px;width:360px;padding:8px;background:#16213e;border:1px solid #444;color:#fff;border-radius:6px;font-size:14px}}
#g{{display:flex;flex-wrap:wrap;gap:8px}}
.c{{background:#16213e;border:1px solid #333;border-radius:8px;padding:8px;width:100px;text-align:center;cursor:pointer}}
.c:hover{{border-color:#e2b96e}}
.c img{{width:60px;height:60px;object-fit:contain}}
.zh{{font-size:11px;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.uid{{font-size:9px;color:#555;word-break:break-all}}
</style></head><body>
<h1>Albion Online 装备图鉴 · {len(items)} 件</h1>
<input id="s" placeholder="搜索中文名 / UniqueName..." oninput="f(this.value)">
<div id="g">{cards}</div>
<script>
function f(q){{q=q.toLowerCase();document.querySelectorAll('.c').forEach(c=>{{c.style.display=c.innerText.toLowerCase().includes(q)||c.title.toLowerCase().includes(q)?'':'none'}})}}
document.querySelectorAll('.c').forEach(c=>c.addEventListener('click',()=>navigator.clipboard.writeText(c.title).then(()=>alert('已复制: '+c.title))))
</script></body></html>"""
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  HTML预览：{html_path}")

    print(f"""
========================================
完成！输出目录：{OUT_DIR}
  items_data.json  — 装备数据（含中文名+图片URL）
  name_map.json    — UniqueName → 中文名 快查表
  preview.html     — 浏览器打开预览
  images/          — 本地图片（需 --images 参数）
========================================""")

if __name__ == "__main__":
    main()
