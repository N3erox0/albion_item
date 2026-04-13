"""
Albion Online 装备数据下载脚本
====================================
数据来源：broderickhyman/ao-bin-dumps（已解密的官方游戏数据）
图片来源：render.albiononline.com 官方 Render API

不需要安装游戏，不需要解密 bin 文件，直接下载即可。

使用方法：
    pip install requests
    python download_items.py                        # 仅下载装备数据 JSON
    python download_items.py --download-images      # 同时下载图片
    python download_items.py --download-images --min-tier 4  # 仅下载 T4+ 装备图片
    python download_items.py --equipment-only       # 仅下载装备（过滤掉种子/建材等）
"""

import json
import os
import sys
import time
import argparse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

# ─── 配置 ──────────────────────────────────────────────────────────────────────

ITEMS_JSON_URL = "https://raw.githubusercontent.com/broderickhyman/ao-bin-dumps/master/formatted/items.json"
RENDER_API     = "https://render.albiononline.com/v1/item/{unique_name}.png?size=217&locale=en"
OUTPUT_DIR     = os.path.join(os.path.dirname(__file__), "albion_items")
IMAGES_DIR     = os.path.join(OUTPUT_DIR, "images")
MAX_WORKERS    = 8   # 并发下载线程数

# 装备相关的 UniqueName 前缀关键词（过滤掉非装备物品）
EQUIPMENT_PREFIXES = [
    # 武器
    "T", 
]

# 装备相关的槽位关键词（UniqueName 中包含这些词的才算装备）
EQUIPMENT_KEYWORDS = [
    # 武器类
    "_MAIN_", "_OFF_", "_2H_", "_QUARTERSTAFF",
    # 防具类
    "_HEAD_", "_ARMOR_", "_SHOES_", "_CAPE",
    # 饰品
    "_TRINKET_", "_BAG", "_MOUNT",
    # 通用装备标识
    "_PLATE_", "_LEATHER_", "_CLOTH_",
    "ARCANE", "CURSED", "FIRE", "FROST", "HOLY", "NATURE",
    "HAMMER", "SWORD", "AXE", "CROSSBOW", "BOW", "SPEAR", "DAGGER",
    "STAFF", "TORCH", "SHIELD", "TOTEM", "ORB", "BOOK",
    "GUARDIAN", "HELLION", "MERCENARY", "ROYAL", "STALKER",
    "SOLDIER", "KNIGHT", "CULTIST", "DRUID", "HUNTER", "MAGE",
]

print_lock = Lock()

def log(msg):
    with print_lock:
        print(msg)

# ─── 下载 items.json ────────────────────────────────────────────────────────────

def download_items_json():
    """从 ao-bin-dumps 下载完整物品列表（含中文名）"""
    log("正在下载 items.json ...")
    try:
        req = urllib.request.Request(
            ITEMS_JSON_URL,
            headers={"User-Agent": "Mozilla/5.0 albion-item-downloader"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        log(f"  下载完成，共 {len(data)} 条物品数据")
        return data
    except Exception as e:
        log(f"  下载失败：{e}")
        sys.exit(1)

# ─── 数据处理 ──────────────────────────────────────────────────────────────────

def parse_tier(unique_name: str) -> int:
    """从 UniqueName 提取等级，如 T4_BAG → 4"""
    if unique_name.startswith("T") and len(unique_name) > 1 and unique_name[1].isdigit():
        return int(unique_name[1])
    return 0

def is_equipment(unique_name: str) -> bool:
    """判断是否为装备（武器/防具/饰品/坐骑等）"""
    name_upper = unique_name.upper()
    return any(kw in name_upper for kw in EQUIPMENT_KEYWORDS)

def build_item_list(raw_data: list, min_tier: int = 0, equipment_only: bool = False) -> list:
    """
    处理原始数据，生成装备清单
    返回格式：
    [
      {
        "uniqueName": "T4_BAG",
        "zhName": "布袋",
        "enName": "Bag",
        "tier": 4,
        "imageUrl": "https://render.albiononline.com/v1/item/T4_BAG.png"
      },
      ...
    ]
    """
    items = []
    skipped = 0

    for raw in raw_data:
        unique_name = raw.get("UniqueName", "")
        if not unique_name:
            continue

        tier = parse_tier(unique_name)

        # 等级过滤
        if min_tier > 0 and tier < min_tier:
            skipped += 1
            continue

        # 装备过滤
        if equipment_only and not is_equipment(unique_name):
            skipped += 1
            continue

        # 提取中英文名
        localized = raw.get("LocalizedNames") or {}
        zh_name = localized.get("ZH-CN") or localized.get("ZH-TW") or ""
        en_name = localized.get("EN-US") or ""

        items.append({
            "uniqueName": unique_name,
            "zhName": zh_name,
            "enName": en_name,
            "tier": tier,
            "index": raw.get("Index", ""),
            "imageUrl": RENDER_API.format(unique_name=unique_name),
        })

    log(f"  筛选后保留 {len(items)} 条，跳过 {skipped} 条")
    return items

# ─── 下载图片 ──────────────────────────────────────────────────────────────────

def download_image(item: dict) -> tuple:
    """下载单张图片，返回 (unique_name, success, message)"""
    unique_name = item["uniqueName"]
    save_path = os.path.join(IMAGES_DIR, f"{unique_name}.png")

    # 断点续传：已存在则跳过
    if os.path.exists(save_path) and os.path.getsize(save_path) > 100:
        return unique_name, True, "skip"

    url = item["imageUrl"]
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 albion-item-downloader"}
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()

        if len(data) < 100:
            return unique_name, False, "empty response"

        with open(save_path, "wb") as f:
            f.write(data)
        return unique_name, True, "ok"

    except urllib.error.HTTPError as e:
        return unique_name, False, f"HTTP {e.code}"
    except Exception as e:
        return unique_name, False, str(e)

def download_all_images(items: list):
    """并发下载所有装备图片"""
    os.makedirs(IMAGES_DIR, exist_ok=True)
    total = len(items)
    done = 0
    fail = 0
    skip = 0

    log(f"\n开始下载 {total} 张图片（{MAX_WORKERS} 线程并发）...")
    log(f"图片保存路径：{IMAGES_DIR}\n")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(download_image, item): item for item in items}
        for future in as_completed(futures):
            unique_name, success, msg = future.result()
            done += 1

            if msg == "skip":
                skip += 1
            elif success:
                pass  # ok
            else:
                fail += 1
                log(f"  [FAIL] {unique_name}: {msg}")

            # 每100张打印一次进度
            if done % 100 == 0 or done == total:
                log(f"  进度：{done}/{total}  成功:{done-fail-skip}  跳过:{skip}  失败:{fail}")

    log(f"\n下载完成！成功:{done-fail-skip}  跳过(已存在):{skip}  失败:{fail}")

# ─── 生成 HTML 预览 ────────────────────────────────────────────────────────────

def generate_html_preview(items: list, use_local_images: bool = False):
    """生成可在浏览器中预览的装备图鉴 HTML"""
    html_path = os.path.join(OUTPUT_DIR, "preview.html")

    # 按 tier 分组
    groups: dict = {}
    for item in items:
        t = item["tier"]
        groups.setdefault(t, []).append(item)

    cards_html = ""
    for tier in sorted(groups.keys(), reverse=True):
        cards_html += f'<h2 class="tier-title">T{tier} 装备</h2><div class="grid">'
        for item in groups[tier]:
            img_src = f"images/{item['uniqueName']}.png" if use_local_images else item["imageUrl"]
            zh = item["zhName"] or item["enName"] or item["uniqueName"]
            en = item["enName"] or item["uniqueName"]
            cards_html += f'''
            <div class="card" title="{item['uniqueName']}">
                <img src="{img_src}" alt="{en}" loading="lazy" onerror="this.src='https://render.albiononline.com/v1/item/{item['uniqueName']}.png'">
                <div class="name zh">{zh}</div>
                <div class="name en">{en}</div>
                <div class="uid">{item['uniqueName']}</div>
            </div>'''
        cards_html += '</div>'

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Albion Online 装备图鉴</title>
<style>
  body {{ font-family: 'Microsoft YaHei', sans-serif; background: #1a1a2e; color: #eee; padding: 20px; }}
  h1 {{ text-align: center; color: #e2b96e; }}
  .tier-title {{ color: #e2b96e; margin-top: 30px; border-bottom: 1px solid #444; padding-bottom: 6px; }}
  .grid {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 20px; }}
  .card {{
    background: #16213e; border: 1px solid #333; border-radius: 8px;
    padding: 8px; width: 110px; text-align: center; cursor: pointer;
    transition: transform .2s; font-size: 11px;
  }}
  .card:hover {{ transform: scale(1.05); border-color: #e2b96e; }}
  .card img {{ width: 64px; height: 64px; object-fit: contain; }}
  .name.zh {{ color: #fff; font-size: 12px; margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .name.en {{ color: #aaa; font-size: 10px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .uid {{ color: #555; font-size: 9px; margin-top: 2px; word-break: break-all; }}
  input#search {{
    display: block; margin: 0 auto 20px; width: 400px; padding: 10px;
    border-radius: 6px; border: 1px solid #444; background: #16213e;
    color: #fff; font-size: 14px;
  }}
  .stats {{ text-align: center; color: #aaa; margin-bottom: 20px; font-size: 13px; }}
</style>
</head>
<body>
<h1>Albion Online 装备图鉴</h1>
<p class="stats">共 {len(items)} 件装备 · 数据来源: ao-bin-dumps · 图片: render.albiononline.com</p>
<input id="search" type="text" placeholder="搜索装备名称或 UniqueName..." oninput="filterCards(this.value)">
<div id="content">{cards_html}</div>
<script>
function filterCards(q) {{
  q = q.toLowerCase();
  document.querySelectorAll('.card').forEach(card => {{
    const text = card.innerText.toLowerCase() + card.title.toLowerCase();
    card.style.display = text.includes(q) ? '' : 'none';
  }});
}}
document.querySelectorAll('.card').forEach(card => {{
  card.addEventListener('click', () => {{
    navigator.clipboard.writeText(card.title).then(() => {{
      alert('已复制 UniqueName: ' + card.title);
    }});
  }});
}});
</script>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    log(f"  HTML 预览已生成：{html_path}")

# ─── 主程序 ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Albion Online 装备数据下载工具")
    parser.add_argument("--download-images", action="store_true", help="同时下载装备图片到本地")
    parser.add_argument("--equipment-only", action="store_true", help="只保留装备（过滤资源/种子等）")
    parser.add_argument("--min-tier", type=int, default=0, help="最低等级过滤（例如 4 = 只下载T4+）")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="并发下载线程数（默认8）")
    args = parser.parse_args()

    global MAX_WORKERS
    MAX_WORKERS = args.workers

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # 1. 下载原始数据
    raw_data = download_items_json()

    # 2. 处理并筛选
    log(f"\n正在处理数据（min_tier={args.min_tier}, equipment_only={args.equipment_only}）...")
    items = build_item_list(raw_data, min_tier=args.min_tier, equipment_only=args.equipment_only)

    # 3. 保存完整 JSON
    items_json_path = os.path.join(OUTPUT_DIR, "items_data.json")
    with open(items_json_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    log(f"  已保存：{items_json_path}")

    # 4. 保存 UniqueName → 中文名 快查映射
    name_map = {item["uniqueName"]: item["zhName"] or item["enName"] for item in items}
    name_map_path = os.path.join(OUTPUT_DIR, "name_map.json")
    with open(name_map_path, "w", encoding="utf-8") as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    log(f"  已保存：{name_map_path}")

    # 5. 下载图片（可选）
    use_local = False
    if args.download_images:
        download_all_images(items)
        use_local = True

    # 6. 生成 HTML 预览
    log("\n正在生成 HTML 预览...")
    generate_html_preview(items, use_local_images=use_local)

    log(f"""
========================================
完成！输出目录：{OUTPUT_DIR}
  items_data.json  — 完整装备数据（UniqueName + 中文名 + 图片URL）
  name_map.json    — UniqueName → 中文名 快查映射
  preview.html     — 浏览器打开即可预览装备图鉴
  images/          — 本地图片（需 --download-images 参数）
========================================
""")

if __name__ == "__main__":
    main()
