"""
Albion Online 装备数据提取工具
==============================
从游戏客户端的 bin 文件中提取装备 UniqueName 和简体中文名称，
并从 render.albiononline.com 下载对应的装备图片到本地。

数据流程（参考 AlbionOnline-StatisticsAnalysis 项目）：
1. 定位游戏安装目录
2. 解密 localization.bin → 解析 XML 获取多语言名称映射
3. 解密 items.bin → 解析 XML 获取装备 UniqueName 列表
4. 通过 UniqueName 匹配简体中文名称
5. 通过 https://render.albiononline.com/v1/item/{UniqueName} 下载图片
"""

import os
import sys
import json
import gzip
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import time
import argparse

# ============================================================
# 游戏数据解密（参考 BinaryDecrypter.cs）
# ============================================================

# DES-CBC 密钥和 IV（与原项目 BinaryDecrypter.cs 完全一致）
DES_KEY = bytes([48, 239, 114, 71, 66, 242, 4, 50])
DES_IV = bytes([14, 166, 220, 137, 219, 237, 220, 79])

# 图片 API 基础 URL（参考 ImageController.cs）
ITEM_IMAGE_BASE_URL = "https://render.albiononline.com/v1/item/"


def decrypt_bin_file(bin_file_path: str) -> bytes:
    """
    解密并解压游戏的 .bin 文件。
    算法：DES-CBC 解密 → GZip 解压
    参考：BinaryDecrypter.cs
    """
    try:
        from Crypto.Cipher import DES
    except ImportError:
        try:
            from Cryptodome.Cipher import DES
        except ImportError:
            print("[错误] 需要安装 pycryptodome: pip install pycryptodome")
            sys.exit(1)

    with open(bin_file_path, "rb") as f:
        encrypted_data = f.read()

    cipher = DES.new(DES_KEY, DES.MODE_CBC, DES_IV)
    decrypted_data = cipher.decrypt(encrypted_data)

    # 去除 PKCS5/PKCS7 填充（最后一个字节是填充长度）
    pad_len = decrypted_data[-1]
    if 1 <= pad_len <= 8:
        decrypted_data = decrypted_data[:-pad_len]

    decompressed_data = gzip.decompress(decrypted_data)

    # 去除 UTF-8 BOM
    if decompressed_data[:3] == b'\xef\xbb\xbf':
        decompressed_data = decompressed_data[3:]

    return decompressed_data


# ============================================================
# 本地化数据解析（参考 LocalizationData.cs）
# ============================================================

ITEM_PREFIX = "@ITEMS_"
DESC_POSTFIX = "_DESC"
ZH_CN_LANG = "ZH-CN"


def parse_localization(localization_data: bytes) -> dict:
    """
    解析 localization.bin 解密后的 XML 数据。
    返回: { tuid: { lang_code: translated_text, ... }, ... }
    参考：LocalizationData.cs 的 LoadDataAsync 方法
    """
    # 过滤不可打印字符
    cleaned = "".join(c for c in localization_data.decode("utf-8", errors="ignore")
                      if not c.isspace() or c in ' \t\n\r')

    root = ET.fromstring(cleaned)
    all_localized = {}

    for tu in root.iter("tu"):
        tuid = tu.get("tuid", "")
        if not tuid:
            continue

        languages = {}
        for tuv in tu.iter("tuv"):
            lang = tuv.get("{http://www.w3.org/XML/1998/namespace}lang", "")
            if not lang:
                lang = tuv.get("xml:lang", "")
            seg = tuv.find("seg")
            if seg is not None and seg.text and lang:
                languages[lang] = seg.text

        if languages:
            all_localized[tuid] = languages

    return all_localized


def extract_item_name_map(all_localized: dict) -> dict:
    """
    提取装备名称映射（仅 @ITEMS_ 开头且不以 _DESC 结尾的条目）。
    返回: { localization_name_variable: { lang: name, ... }, ... }
    """
    name_map = {}
    for tuid, languages in all_localized.items():
        upper_tuid = tuid.upper()
        if upper_tuid.startswith(ITEM_PREFIX) and not upper_tuid.endswith(DESC_POSTFIX):
            name_map[tuid] = languages
    return name_map


# ============================================================
# 装备数据解析（参考 ItemData.cs）
# ============================================================

def parse_items(items_data: bytes, item_name_map: dict) -> list:
    """
    解析 items.bin 解密后的 XML 数据，提取装备列表。
    返回: [{ "uniqueName", "zhName", "enName", "tier", "level", "slot" }, ...]
    参考：ItemData.cs 的 ExtractFromByteArray 方法
    """
    cleaned = "".join(c for c in items_data.decode("utf-8", errors="ignore")
                      if not c.isspace() or c in ' \t\n\r')

    root = ET.fromstring(cleaned)
    items = []

    for node in root:
        if not hasattr(node, 'tag') or node.tag is None:
            continue

        unique_name = node.get("uniquename", "")
        if not unique_name:
            continue

        enchantment_level = node.get("enchantmentlevel", "0")
        desc_variable = node.get("descvariable0", "")

        # 构建 UniqueName（含精炼等级）
        enchantment_suffix = ""
        if enchantment_level and enchantment_level != "0":
            enchantment_suffix = f"@{enchantment_level}"

        full_unique_name = unique_name + enchantment_suffix

        # 确定本地化名称变量
        # 参考 ItemData.cs: 优先使用 descvariable0，ARTEFACT 类型使用 @ITEMS_ 前缀
        if "ARTEFACT" in unique_name.upper():
            loc_name_var = ITEM_PREFIX + unique_name
        elif desc_variable:
            loc_name_var = desc_variable
        else:
            loc_name_var = ITEM_PREFIX + unique_name

        # 获取多语言名称（不区分大小写匹配）
        zh_name = ""
        en_name = ""
        for key, langs in item_name_map.items():
            if key.upper() == loc_name_var.upper():
                zh_name = langs.get(ZH_CN_LANG, "")
                en_name = langs.get("EN-US", "") or langs.get("EN-US", "")
                break

        # 解析 Tier 和 Level
        tier = -1
        level = 0
        if unique_name.startswith("T"):
            try:
                tier = int(unique_name[1])
            except (ValueError, IndexError):
                pass
        if enchantment_level and enchantment_level != "0":
            try:
                level = int(enchantment_level)
            except ValueError:
                pass

        # 解析 Slot 类型（参考 SlotType.cs）
        slot = parse_slot_type(node)

        items.append({
            "uniqueName": full_unique_name,
            "zhName": zh_name,
            "enName": en_name,
            "tier": tier,
            "level": level,
            "slot": slot,
        })

        # 处理 enchantments 子节点（精炼等级变体）
        enchantments_elem = None
        for child in node:
            if child.tag == "enchantments":
                enchantments_elem = child
                break

        if enchantments_elem is not None:
            for ench_child in enchantments_elem:
                ench_level = ench_child.get("enchantmentlevel", "")
                if ench_level and ench_level != "0":
                    ench_unique_name = f"{unique_name}@{ench_level}"

                    ench_loc_name_var = ITEM_PREFIX + unique_name if "ARTEFACT" in unique_name.upper() else (
                        desc_variable if desc_variable else ITEM_PREFIX + unique_name)

                    ench_zh = ""
                    ench_en = ""
                    for key, langs in item_name_map.items():
                        if key.upper() == ench_loc_name_var.upper():
                            ench_zh = langs.get(ZH_CN_LANG, "")
                            ench_en = langs.get("EN-US", "") or langs.get("EN-US", "")
                            break

                    try:
                        ench_tier = int(unique_name[1]) if unique_name.startswith("T") else -1
                    except (ValueError, IndexError):
                        ench_tier = -1
                    try:
                        ench_lvl = int(ench_level)
                    except ValueError:
                        ench_lvl = 0

                    items.append({
                        "uniqueName": ench_unique_name,
                        "zhName": ench_zh,
                        "enName": ench_en,
                        "tier": ench_tier,
                        "level": ench_lvl,
                        "slot": slot,
                    })

    return items


def parse_slot_type(node) -> str:
    """解析装备槽位类型"""
    slot_elem = None
    for child in node:
        if child.tag == "slot":
            slot_elem = child
            break

    if slot_elem is not None:
        slot_type = slot_elem.get("type", "")
        slot_map = {
            "food": "Food",
            "potion": "Potion",
            "mainhand": "MainHand",
            "offhand": "OffHand",
            "cape": "Cape",
            "bag": "Bag",
            "armor": "Armor",
            "head": "Head",
            "shoes": "Shoes",
            "mount": "Mount",
        }
        return slot_map.get(slot_type.lower(), slot_type)

    return ""


# ============================================================
# 图片下载
# ============================================================

def download_image(unique_name: str, output_dir: str, timeout: int = 10) -> tuple:
    """
    下载单个装备图片。
    返回: (uniqueName, success: bool, error_msg: str)
    参考：ImageController.cs 的 GetItemImage → SaveImageLocal
    """
    url = f"{ITEM_IMAGE_BASE_URL}{unique_name}"
    file_path = os.path.join(output_dir, f"{unique_name}.png")

    # 跳过已存在的文件
    if os.path.exists(file_path):
        return (unique_name, True, "already_exists")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=timeout) as response:
            data = response.read()

            # 检查是否为有效图片（非 404 页面或空内容）
            content_type = response.headers.get("Content-Type", "")
            if "image" not in content_type and len(data) < 100:
                return (unique_name, False, "not_image")

            with open(file_path, "wb") as f:
                f.write(data)

        return (unique_name, True, "downloaded")

    except HTTPError as e:
        if e.code == 404:
            return (unique_name, False, "404")
        return (unique_name, False, f"HTTP {e.code}")
    except Exception as e:
        return (unique_name, False, str(e))


def batch_download_images(items: list, output_dir: str, max_workers: int = 8, filter_tier: int = 0) -> dict:
    """
    批量下载装备图片。
    filter_tier: 最小阶数过滤（0=不过滤，4=只下载T4及以上）
    """
    os.makedirs(output_dir, exist_ok=True)

    # 过滤装备
    target_items = items
    if filter_tier > 0:
        target_items = [i for i in items if i["tier"] >= filter_tier]

    total = len(target_items)
    success_count = 0
    skip_count = 0
    fail_count = 0
    fail_items = []

    print(f"\n开始下载 {total} 件装备图片（并发: {max_workers}，目标目录: {output_dir}）")
    print("=" * 60)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(download_image, item["uniqueName"], output_dir): item
            for item in target_items
        }

        completed = 0
        for future in as_completed(futures):
            completed += 1
            unique_name, ok, msg = future.result()

            if ok:
                if msg == "already_exists":
                    skip_count += 1
                else:
                    success_count += 1
            else:
                fail_count += 1
                fail_items.append((unique_name, msg))

            if completed % 100 == 0 or completed == total:
                print(f"  进度: {completed}/{total} | 下载: {success_count} | 跳过: {skip_count} | 失败: {fail_count}")

    print(f"\n下载完成！")
    print(f"  总计: {total}")
    print(f"  成功: {success_count}")
    print(f"  跳过(已存在): {skip_count}")
    print(f"  失败: {fail_count}")

    if fail_items and fail_count <= 50:
        print(f"\n失败列表:")
        for name, err in fail_items[:50]:
            print(f"  - {name}: {err}")

    return {"total": total, "success": success_count, "skip": skip_count, "fail": fail_count}


# ============================================================
# 游戏目录查找
# ============================================================

def find_game_directory() -> str:
    """
    自动查找 Albion Online 游戏安装目录。
    在 Windows 上查找注册表和常见安装路径。
    """
    if sys.platform == "win32":
        import winreg

        # 方法1：通过 Steam 注册表
        steam_paths = [
            os.path.join(p, "steamapps", "common", "Albion Online")
            for p in [
                r"C:\Program Files (x86)\Steam",
                r"C:\Program Files\Steam",
                r"D:\Steam",
                r"D:\SteamLibrary",
                r"E:\Steam",
            ]
        ]
        for p in steam_paths:
            if os.path.isfile(os.path.join(p, "Albion-Online_Data", "StreamingAssets", "GameData", "items.bin")):
                return p

        # 方法2：通过 Launcher 安装路径
        launcher_paths = [
            r"C:\Program Files (x86)\Albion Online",
            r"C:\Program Files\Albion Online",
            r"C:\Games\Albion Online",
            r"D:\Games\Albion Online",
        ]
        for p in launcher_paths:
            if os.path.isfile(os.path.join(p, "Albion-Online_Data", "StreamingAssets", "GameData", "items.bin")):
                return p

        # 方法3：通过 Windows 注册表查找
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")
            i = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(key, i)
                    subkey = winreg.OpenKey(key, subkey_name)
                    try:
                        display_name = winreg.QueryValueEx(subkey, "DisplayName")[0]
                        install_location = winreg.QueryValueEx(subkey, "InstallLocation")[0]
                        if "albion" in display_name.lower() and install_location:
                            if os.path.isfile(os.path.join(install_location, "Albion-Online_Data", "StreamingAssets", "GameData", "items.bin")):
                                return install_location
                    except (FileNotFoundError, OSError):
                        pass
                    finally:
                        winreg.CloseKey(subkey)
                    i += 1
                except OSError:
                    break
            winreg.CloseKey(key)
        except Exception:
            pass

    return ""


# ============================================================
# 生成预览 HTML
# ============================================================

def generate_preview_html(items: list, output_path: str, filter_tier: int = 0):
    """生成装备预览 HTML 页面"""
    filtered = items if filter_tier == 0 else [i for i in items if i["tier"] >= filter_tier]
    # 按槽位分组
    slot_order = ["Head", "Armor", "Shoes", "MainHand", "OffHand", "Cape", "Bag", "Mount", "Food", "Potion"]
    groups = {}
    for item in filtered:
        slot = item.get("slot", "Other")
        if slot not in groups:
            groups[slot] = []
        groups[slot].append(item)

    html_parts = ["""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>Albion Online 装备图鉴</title>
<style>
  body { font-family: "Microsoft YaHei", sans-serif; background: #1a1a2e; color: #eee; margin: 0; padding: 20px; }
  h1 { text-align: center; color: #e94560; }
  .slot-section { margin: 30px 0; }
  .slot-title { font-size: 20px; color: #0f3460; background: #e94560; padding: 8px 16px; border-radius: 4px; margin-bottom: 12px; }
  .items-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
  .item-card { background: #16213e; border: 1px solid #333; border-radius: 6px; padding: 8px; text-align: center; }
  .item-card img { width: 80px; height: 80px; image-rendering: pixelated; }
  .item-name { font-size: 12px; margin-top: 4px; color: #ccc; word-break: break-all; }
  .item-unique { font-size: 10px; color: #888; word-break: break-all; }
  .tier-badge { display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 10px; font-weight: bold; }
  .t4 { background: #fff; color: #333; }
  .t5 { background: #1eff00; color: #000; }
  .t6 { background: #0070dd; color: #fff; }
  .t7 { background: #a335ee; color: #fff; }
  .t8 { background: #ff8000; color: #fff; }
  .stats { text-align: center; margin: 20px 0; padding: 16px; background: #16213e; border-radius: 8px; }
</style>
</head>
<body>
"""]

    total = len(filtered)
    with_zh = sum(1 for i in filtered if i["zhName"])
    html_parts.append(f"""
<div class="stats">
  <p>总装备数: <strong>{total}</strong> | 有中文名: <strong>{with_zh}</strong> | 无中文名: <strong>{total - with_zh}</strong></p>
  <p>图片基础URL: <code>{ITEM_IMAGE_BASE_URL}{{UniqueName}}</code></p>
</div>
""")

    for slot in slot_order:
        if slot not in groups:
            continue
        html_parts.append(f'<div class="slot-section"><div class="slot-title">{slot} ({len(groups[slot])})</div><div class="items-grid">')
        for item in groups[slot]:
            tier_class = f"t{item['tier']}" if 4 <= item["tier"] <= 8 else ""
            img_src = f"{ITEM_IMAGE_BASE_URL}{item['uniqueName']}"
            name = item["zhName"] or item["enName"] or item["uniqueName"]
            html_parts.append(f"""<div class="item-card">
  <span class="tier-badge {tier_class}">T{item["tier"]}.{item["level"]}</span>
  <img src="{img_src}" alt="{item['uniqueName']}" onerror="this.style.display='none'">
  <div class="item-name">{name}</div>
  <div class="item-unique">{item['uniqueName']}</div>
</div>""")
        html_parts.append('</div></div>')

    # 其他未分类
    other_slots = set(groups.keys()) - set(slot_order)
    for slot in sorted(other_slots):
        html_parts.append(f'<div class="slot-section"><div class="slot-title">{slot} ({len(groups[slot])})</div><div class="items-grid">')
        for item in groups[slot]:
            img_src = f"{ITEM_IMAGE_BASE_URL}{item['uniqueName']}"
            name = item["zhName"] or item["enName"] or item["uniqueName"]
            html_parts.append(f"""<div class="item-card">
  <img src="{img_src}" alt="{item['uniqueName']}" onerror="this.style.display='none'">
  <div class="item-name">{name}</div>
  <div class="item-unique">{item['uniqueName']}</div>
</div>""")
        html_parts.append('</div></div>')

    html_parts.append("</body></html>")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html_parts))

    print(f"\n预览页面已生成: {output_path}")


# ============================================================
# 主流程
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Albion Online 装备数据提取工具 - 从游戏文件提取装备名称并下载图片",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  # 自动查找游戏目录，提取所有装备数据（仅 JSON，不下载图片）
  python albion_item_extractor.py

  # 指定游戏目录
  python albion_item_extractor.py --game-dir "D:\\Games\\Albion Online"

  # 提取数据 + 下载 T4 以上装备图片
  python albion_item_extractor.py --download --min-tier 4

  # 仅下载图片（使用已有的 items_data.json）
  python albion_item_extractor.py --download-only

  # 自定义输出目录
  python albion_item_extractor.py --download --output-dir "./my_items"
"""
    )
    parser.add_argument("--game-dir", type=str, default="",
                        help="Albion Online 游戏安装目录（留空则自动查找）")
    parser.add_argument("--output-dir", type=str, default="./albion_items",
                        help="输出目录（默认: ./albion_items）")
    parser.add_argument("--download", action="store_true",
                        help="是否下载装备图片到本地")
    parser.add_argument("--download-only", action="store_true",
                        help="仅下载图片（使用已有的 items_data.json）")
    parser.add_argument("--min-tier", type=int, default=0,
                        help="最小装备阶数过滤（0=全部, 4=T4以上）")
    parser.add_argument("--workers", type=int, default=8,
                        help="并发下载线程数（默认: 8）")
    parser.add_argument("--no-html", action="store_true",
                        help="不生成预览 HTML")

    args = parser.parse_args()

    output_dir = args.output_dir
    os.makedirs(output_dir, exist_ok=True)

    # ========== 模式1: 仅下载图片 ==========
    if args.download_only:
        json_path = os.path.join(output_dir, "items_data.json")
        if not os.path.exists(json_path):
            print(f"[错误] 未找到 {json_path}，请先运行提取")
            sys.exit(1)

        with open(json_path, "r", encoding="utf-8") as f:
            items = json.load(f)

        print(f"从 {json_path} 加载了 {len(items)} 件装备")
        img_dir = os.path.join(output_dir, "images")
        batch_download_images(items, img_dir, max_workers=args.workers, filter_tier=args.min_tier)

        if not args.no_html:
            generate_preview_html(items, os.path.join(output_dir, "items_preview.html"), args.min_tier)
        return

    # ========== 模式2: 完整提取 ==========
    game_dir = args.game_dir
    if not game_dir:
        print("正在查找 Albion Online 游戏安装目录...")
        game_dir = find_game_directory()
        if not game_dir:
            print("[错误] 未找到游戏安装目录，请使用 --game-dir 手动指定")
            print("  例如: python albion_item_extractor.py --game-dir \"D:\\Games\\Albion Online\"")
            sys.exit(1)

    print(f"游戏目录: {game_dir}")

    game_data_dir = os.path.join(game_dir, "Albion-Online_Data", "StreamingAssets", "GameData")
    items_bin = os.path.join(game_data_dir, "items.bin")
    loc_bin = os.path.join(game_data_dir, "localization.bin")

    # 验证文件存在
    for path, name in [(items_bin, "items.bin"), (loc_bin, "localization.bin")]:
        if not os.path.isfile(path):
            print(f"[错误] 未找到 {name}: {path}")
            print("请确认游戏目录正确且游戏已完整安装/更新")
            sys.exit(1)

    # Step 1: 解析本地化数据
    print("\n[1/3] 解析 localization.bin ...")
    t0 = time.time()
    loc_data = decrypt_bin_file(loc_bin)
    all_localized = parse_localization(loc_data)
    item_name_map = extract_item_name_map(all_localized)
    print(f"  解析完成，耗时 {time.time() - t0:.1f}s")
    print(f"  总本地化条目: {len(all_localized)}")
    print(f"  装备名称条目: {len(item_name_map)}")

    # 统计中文条目
    zh_count = sum(1 for langs in item_name_map.values() if ZH_CN_LANG in langs)
    print(f"  含简体中文名: {zh_count}")

    # Step 2: 解析装备数据
    print("\n[2/3] 解析 items.bin ...")
    t0 = time.time()
    items_data = decrypt_bin_file(items_bin)
    items = parse_items(items_data, item_name_map)
    print(f"  解析完成，耗时 {time.time() - t0:.1f}s")
    print(f"  总装备数: {len(items)}")

    # 统计
    with_zh = sum(1 for i in items if i["zhName"])
    with_tier = sum(1 for i in items if i["tier"] > 0)
    print(f"  有中文名: {with_zh}")
    print(f"  有阶数: {with_tier}")

    # 保存 JSON 数据
    json_path = os.path.join(output_dir, "items_data.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"\n  数据已保存: {json_path}")

    # 保存纯名称映射（UniqueName → 中文名）
    name_map_path = os.path.join(output_dir, "items_name_map.json")
    name_map = {}
    for item in items:
        name_map[item["uniqueName"]] = {
            "zh": item["zhName"],
            "en": item["enName"],
            "tier": item["tier"],
            "level": item["level"],
            "slot": item["slot"],
        }
    with open(name_map_path, "w", encoding="utf-8") as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"  名称映射已保存: {name_map_path}")

    # Step 3: 下载图片（可选）
    if args.download:
        print(f"\n[3/3] 下载装备图片 ...")
        img_dir = os.path.join(output_dir, "images")
        batch_download_images(items, img_dir, max_workers=args.workers, filter_tier=args.min_tier)
    else:
        print(f"\n[3/3] 跳过图片下载（使用 --download 启用）")
        print(f"  图片 URL 模板: {ITEM_IMAGE_BASE_URL}{{UniqueName}}")
        print(f"  示例: {ITEM_IMAGE_BASE_URL}T4_BAG")

    # 生成预览 HTML
    if not args.no_html:
        generate_preview_html(items, os.path.join(output_dir, "items_preview.html"), args.min_tier)

    print(f"\n{'=' * 60}")
    print(f"全部完成！输出目录: {os.path.abspath(output_dir)}")
    print(f"  items_data.json   - 完整装备数据（含所有字段）")
    print(f"  items_name_map.json - UniqueName 到中文名的映射")
    if args.download:
        print(f"  images/            - 装备图片文件夹")
    print(f"  items_preview.html - 浏览器预览页面")


if __name__ == "__main__":
    main()
