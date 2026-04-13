# AlbionOnline 装备名称与图片数据

从 [AlbionOnline-StatisticsAnalysis](https://github.com/Triky313/AlbionOnline-StatisticsAnalysis) 项目中提取的装备名称和图片相关文件。

## 项目说明

该项目是 Albion Online 的统计分析工具（C# / WPF），装备数据**不是以静态文件形式存储**在仓库中，而是：

1. **装备名称**：通过 `Extractor` 模块从游戏客户端的二进制文件（`items.bin`）中提取，生成 `items.json` 和 `indexedItems.json`
2. **装备图片**：通过 Albion Online 官方 Render API 动态获取

## 装备图片 URL 规则

装备图片通过以下 URL 模板获取：

```
https://render.albiononline.com/v1/item/{UniqueName}
```

**示例：**
- `https://render.albiononline.com/v1/item/T4_BAG` - T4 背包
- `https://render.albiononline.com/v1/item/T5_HEAD_PLATE_SET1` - T5 板甲头盔套装1
- `https://render.albiononline.com/v1/item/T6_2H_CLAYMORE@2` - T6.2 精炼双手阔剑

其中 `UniqueName` 是装备的唯一标识符，格式通常为：`T{阶数}_{部位}_{类型}_{套装}@{精炼等级}`

## 文件夹结构

```
AlbionOnline-ItemData/
├── README.md                  # 本说明文件
├── Extractor/                 # 装备数据提取器（核心模块）
│   ├── Enums/                 # 提取器枚举定义
│   ├── BinaryDecrypter.cs     # 二进制解密器
│   ├── BinaryDumper.cs        # 二进制转储（提取为JSON/XML）
│   ├── Extractor.cs           # 主提取器类
│   ├── ExtractorUtilities.cs  # 提取工具类
│   ├── IdContainer.cs         # ID容器基类
│   ├── ItemContainer.cs       # 装备数据容器（含多语言名称）
│   ├── ItemData.cs            # 装备数据解析（从items.bin提取）
│   └── LocalizationData.cs    # 本地化数据加载
├── Common/                    # 公共控制器
│   ├── ImageController.cs     # 🔑 装备图片控制器（含图片URL构建逻辑）
│   └── ItemController.cs      # 🔑 装备控制器（加载/解析装备数据）
├── Models/                    # 数据模型
│   ├── ItemsJsonModel/        # items.json 对应的模型
│   │   ├── EquipmentItem.cs   # 装备物品模型
│   │   ├── ConsumableItem.cs  # 消耗品模型
│   │   ├── SimpleItem.cs      # 简单物品模型
│   │   └── ...                # 其他物品类型
│   ├── Item.cs                # 装备基础模型（含Icon属性→调用ImageController）
│   ├── EquipmentItemInternal.cs # 装备内部模型
│   └── ...                    # 其他模型
├── GameFileData/              # 游戏文件数据处理
│   ├── GameData.cs            # 游戏数据加载逻辑
│   └── Models/                # 游戏数据模型
├── Localization/              # 本地化（多语言装备名称）
│   ├── localization.json      # 本地化数据文件
│   ├── Localization.cs        # 本地化管理
│   └── ...                    # 其他本地化相关
└── Enumerations/              # 枚举定义
    ├── ItemType.cs            # 物品类型枚举
    ├── SlotType.cs            # 装备槽位枚举
    ├── Tier.cs                # 阶数枚举
    └── ...                    # 其他枚举
```

## 关键文件说明

### `Extractor/ItemData.cs`
从游戏的 `items.bin` 中提取装备数据，核心字段包括：
- **UniqueName**: 装备唯一名称（如 `T4_BAG`、`T5_HEAD_PLATE_SET1@2`）
- **LocalizedNames**: 多语言装备名称（Dictionary，key为语言代码）
- **LocalizedDescriptions**: 多语言描述

### `Extractor/ItemContainer.cs`
装备数据容器类，定义了：
- `LocalizationNameVariable` - 本地化名称变量Key
- `LocalizationDescriptionVariable` - 本地化描述变量Key
- `LocalizedNames` - 多语言名称字典
- `LocalizedDescriptions` - 多语言描述字典

### `Common/ImageController.cs`
装备图片控制器，核心方法：
```csharp
// 获取装备图片
GetItemImage(uniqueName) 
// 实际调用：https://render.albiononline.com/v1/item/{uniqueName}
```

### `Common/ItemController.cs`
装备数据控制器，负责：
- 加载 `items.json` 和 `indexedItems.json`
- 解析装备阶数（Tier）、等级（Level）
- 提供装备搜索和查询功能

### `Models/ItemsJsonModel/EquipmentItem.cs`
定义了完整的装备物品 JSON 模型，包含所有装备属性字段。

## 如何使用装备图片

无需本地存储图片，直接通过 Render API 获取：

```javascript
// JavaScript 示例
const getItemImageUrl = (uniqueName) => 
  `https://render.albiononline.com/v1/item/${uniqueName}`;

// 例如
getItemImageUrl('T4_BAG');           // T4背包
getItemImageUrl('T5_HEAD_PLATE_SET1'); // T5板甲头盔
getItemImageUrl('T6_2H_CLAYMORE@2');   // T6.2精炼双手阔剑
```

## 一键提取脚本

### `albion_item_extractor.py`

基于以上原项目的解密和提取逻辑，用 Python 重写的独立提取工具。功能：

1. 自动查找（或手动指定）Albion Online 游戏安装目录
2. 解密 `localization.bin` → 提取所有装备的简体中文名称
3. 解密 `items.bin` → 提取所有装备的 UniqueName、Tier、Level、Slot
4. 可选：批量下载装备图片到本地（并发下载，支持断点续传）
5. 自动生成装备图鉴 HTML 预览页面

### 前置依赖

```bash
pip install pycryptodome
```

### 使用方式

```bash
# 1. 自动查找游戏目录，提取所有装备数据（仅生成 JSON）
python albion_item_extractor.py

# 2. 指定游戏目录
python albion_item_extractor.py --game-dir "D:\Games\Albion Online"

# 3. 提取数据 + 下载 T4 以上装备图片到本地
python albion_item_extractor.py --download --min-tier 4

# 4. 仅下载图片（基于已提取的 items_data.json）
python albion_item_extractor.py --download-only

# 5. 自定义输出目录和并发数
python albion_item_extractor.py --download --output-dir "./my_items" --workers 16
```

### 输出文件

```
albion_items/
├── items_data.json        # 完整装备数据（UniqueName, zhName, enName, tier, level, slot）
├── items_name_map.json    # UniqueName → 中文名的快速查找映射
├── items_preview.html     # 浏览器打开即可预览装备图鉴（图片走在线API）
└── images/                # 本地下载的装备图片文件夹（需 --download 参数）
    ├── T4_BAG.png
    ├── T5_HEAD_PLATE_SET1.png
    └── ...
```

### 数据流程

```
游戏安装目录
├── Albion-Online_Data/
│   └── StreamingAssets/
│       └── GameData/
│           ├── items.bin          ← 装备数据（DES-CBC 加密 + GZip 压缩）
│           └── localization.bin   ← 多语言名称（同上）
                    │
                    ▼  BinaryDecrypter.cs 解密逻辑
              UTF-8 XML 数据
                    │
                    ▼  ItemData.cs / LocalizationData.cs 解析逻辑
        UniqueName + 简体中文名 + Tier + Level + Slot
                    │
                    ▼  ImageController.cs 图片URL逻辑
        https://render.albiononline.com/v1/item/{UniqueName}
```

## 数据源

- **原始仓库**: https://github.com/Triky313/AlbionOnline-StatisticsAnalysis
- **Render API**: https://render.albiononline.com/v1/item/{UniqueName}
- **数据项目**: https://www.albion-online-data.com/
