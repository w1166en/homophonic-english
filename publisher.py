"""
publisher.py - 多平台发布模块
支持：抖音、视频号、小红书
模式1 - 素材包模式：准备完整发布素材包 + HTML总览 + 快捷复制
模式2 - 半自动模式：打开创作者页面 + 逐步引导
模式3 - 全自动模式：Selenium自动上传（需安装selenium）
"""

import json
import os
import sys
import time
import shutil
import subprocess
from pathlib import Path
from datetime import datetime


# ============================================================
# 平台配置
# ============================================================

PLATFORM_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "shipinhao": "https://channels.weixin.qq.com/",
    "xiaohongshu": "https://creator.xiaohongshu.com/publish/publish",
}

PLATFORM_NOTES = {
    "douyin": {
        "name": "抖音",
        "tips": "创作者中心上传 → 选择视频 → 粘贴标题和描述 → 添加话题标签 → 发布",
        "title_max": 30,
        "desc_max": 300,
    },
    "shipinhao": {
        "name": "视频号",
        "tips": "视频号助手 → 上传视频 → 填写描述和话题 → 发布（需在微信端确认）",
        "title_max": 30,
        "desc_max": 1000,
    },
    "xiaohongshu": {
        "name": "小红书",
        "tips": "创作者中心 → 发布视频 → 粘贴标题和正文 → 添加话题标签 → 发布",
        "title_max": 20,
        "desc_max": 1000,
    },
}


def load_config(config_path="config.json"):
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_publish_queue(queue_file):
    with open(queue_file, "r", encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# 平台内容适配
# ============================================================

def prepare_platform_content(item, platform):
    """
    为指定平台适配发布内容（标题长度、描述格式、标签格式等）
    """
    notes = PLATFORM_NOTES.get(platform, {})
    title_max = notes.get("title_max", 30)
    desc_max = notes.get("desc_max", 300)

    title = item.get("title", "")
    description = item.get("description", "")
    tags = item.get("tags", [])

    if platform == "douyin":
        tag_str = " ".join([f"#{t}" for t in tags[:5]])
        full_desc = f"{description}\n{tag_str}"
        if len(full_desc) > desc_max:
            full_desc = full_desc[: desc_max - 3] + "..."

    elif platform == "shipinhao":
        tag_str = " ".join([f"#{t}#" for t in tags[:5]])
        full_desc = f"{description}\n\n{tag_str}"

    elif platform == "xiaohongshu":
        if len(title) > title_max:
            title = title[: title_max - 1] + "…"
        tag_str = " ".join([f"#{t}#" for t in tags[:8]])
        full_desc = f"{description}\n\n{tag_str}"
    else:
        full_desc = description

    return {
        "platform": platform,
        "platform_name": notes.get("name", platform),
        "video_file": item["video_file"],
        "title": title[:title_max] if len(title) > title_max else title,
        "description": full_desc,
        "tags": tags,
        "episode_number": item.get("episode_number", 0),
        "word": item.get("word", ""),
    }


def prepare_all_platforms(queue, config):
    """为所有视频在所有目标平台上准备发布内容"""
    platforms = config.get("platforms", ["douyin", "shipinhao", "xiaohongshu"])
    all_content = []
    for item in queue:
        for platform in platforms:
            all_content.append(prepare_platform_content(item, platform))
    return all_content


# ============================================================
# 素材包模式（推荐）
# ============================================================

def create_publish_package(all_content, output_dir="publish_queue"):
    """
    创建发布素材包：
    - 每条视频 × 每个平台 → 一个文件夹
    - 内含：视频文件、发布信息.txt、快捷复制.bat
    - 外层：发布清单.json + 发布总览.html
    """
    output_path = Path(output_dir)
    date_str = datetime.now().strftime("%Y%m%d")
    package_dir = output_path / f"release_{date_str}"
    package_dir.mkdir(parents=True, exist_ok=True)

    manifest = []

    for content in all_content:
        ep = content["episode_number"]
        word = content["word"]
        platform = content["platform"]
        platform_name = content["platform_name"]

        item_dir = package_dir / f"ep{ep:03d}_{word}" / platform
        item_dir.mkdir(parents=True, exist_ok=True)

        # 复制视频
        src_video = content["video_file"]
        dst_video = None
        if os.path.exists(src_video):
            dst_video = item_dir / Path(src_video).name
            shutil.copy2(src_video, dst_video)

        # 发布信息卡
        info_card = f"""{'=' * 50}
发布平台：{platform_name}
视频文件：{Path(src_video).name if dst_video else '未找到'}
集数：EP{ep:03d}
{'=' * 50}

【标题】（复制粘贴到平台）
{content['title']}

【描述/正文】（复制粘贴到平台）
{content['description']}

【标签】（逐个添加到平台）
{', '.join(content['tags'])}

{'=' * 50}
发布步骤：
{PLATFORM_NOTES.get(platform, {}).get('tips', '上传视频 → 填写信息 → 发布')}
{'=' * 50}
"""
        with open(item_dir / "发布信息.txt", "w", encoding="utf-8") as f:
            f.write(info_card)

        # 快捷复制 bat（Windows 友好）
        bat = f"""@echo off
chcp 65001 >nul
echo ========================================
echo  {platform_name} - EP{ep:03d} {word}
echo ========================================
echo.
echo [标题] 已复制到剪贴板:
echo   {content['title']}
echo {content['title']}| clip
echo.
pause
echo.
echo [描述] 已复制到剪贴板:
echo   {content['description'][:60]}...
(
echo {content['description']}
)| clip
echo.
pause
"""
        with open(item_dir / "快捷复制.bat", "w", encoding="utf-8") as f:
            f.write(bat)

        manifest.append({
            "episode": ep,
            "word": word,
            "platform": platform,
            "platform_name": platform_name,
            "directory": str(item_dir),
            "video": str(dst_video) if dst_video else None,
            "title": content["title"],
        })

    # 保存清单
    with open(package_dir / "发布清单.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # 生成 HTML 总览
    _generate_overview_html(manifest, package_dir)

    print(f"\n✓ 发布素材包: {package_dir}")
    print(f"  共 {len(manifest)} 条待发布")
    return str(package_dir)


def _generate_overview_html(manifest, output_dir):
    """生成 HTML 总览页面"""
    rows = ""
    for item in manifest:
        rows += f"""
        <tr>
            <td>EP{item['episode']:03d}</td>
            <td>{item['word']}</td>
            <td><strong>{item['platform_name']}</strong></td>
            <td>{item['title']}</td>
            <td><a href="{item['directory']}" target="_blank">打开文件夹</a></td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<title>谐音英语 - 发布总览</title>
<style>
body{{font-family:"Microsoft YaHei",sans-serif;padding:20px;background:#f5f5f5}}
h1{{color:#333}}
table{{width:100%;border-collapse:collapse;background:#fff;box-shadow:0 2px 8px rgba(0,0,0,.1)}}
th,td{{padding:12px 16px;text-align:left;border-bottom:1px solid #eee}}
th{{background:#4A90D9;color:#fff;font-weight:600}}
tr:hover{{background:#f0f7ff}}
a{{color:#4A90D9;text-decoration:none}}
a:hover{{text-decoration:underline}}
.stats{{margin:16px 0;color:#666}}
</style></head><body>
<h1>🎬 谐音英语短视频 - 发布总览</h1>
<p class="stats">共 {len(manifest)} 条待发布 | {datetime.now().strftime('%Y-%m-%d')}</p>
<table>
<thead><tr><th>集数</th><th>单词</th><th>平台</th><th>标题</th><th>操作</th></tr></thead>
<tbody>{rows}</tbody>
</table></body></html>"""

    with open(Path(output_dir) / "发布总览.html", "w", encoding="utf-8") as f:
        f.write(html)


# ============================================================
# 半自动模式
# ============================================================

def open_creator_page(platform):
    """打开平台创作者上传页面"""
    url = PLATFORM_URLS.get(platform)
    if not url:
        print(f"  ✗ 未知平台: {platform}")
        return False
    print(f"  → 打开 {platform} 创作者页面...")
    os.startfile(url)
    return True


def semi_auto_publish(publish_queue, platforms=None):
    """半自动模式：准备素材 → 打开上传页面 → 用户手动上传"""
    if platforms is None:
        platforms = ["douyin"]

    print("=== 半自动发布模式 ===\n")
    for i, item in enumerate(publish_queue):
        print(f"\n--- 视频 {i+1}/{len(publish_queue)}: {item['title']} ---")
        content = prepare_platform_content(item, platforms[0])
        print(f"  标题: {content['title']}")
        print(f"  描述: {content['description'][:80]}...")

        video_abs = str(Path(item["video_file"]).resolve())
        try:
            subprocess.run(
                ["clip"], input=video_abs.encode("gbk"),
                check=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            print(f"  ✓ 视频路径已复制到剪贴板")
        except Exception:
            print(f"  → 视频路径: {video_abs}")

        for platform in platforms:
            print(f"\n  [{PLATFORM_NOTES.get(platform, {}).get('name', platform)}]")
            open_creator_page(platform)
            if i < len(publish_queue) - 1 or platform != platforms[-1]:
                input("  ⏎  上传完成后按回车继续...")

    print("\n✓ 发布流程完成！")


# ============================================================
# 全自动模式（Selenium）
# ============================================================

def check_selenium():
    try:
        from selenium import webdriver
        return True
    except ImportError:
        print("  ✗ Selenium 未安装。运行: python -m pip install selenium")
        return False


def _selenium_upload_douyin(item, driver):
    """抖音 Selenium 自动上传"""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    driver.get(PLATFORM_URLS["douyin"])
    time.sleep(3)

    try:
        upload_input = WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, 'input[type="file"]'))
        )
        video_path = str(Path(item["video_file"]).resolve())
        upload_input.send_keys(video_path)
        print("  → 视频已选择，等待上传...")
        time.sleep(10)

        try:
            editor = driver.find_element(By.CSS_SELECTOR, '[contenteditable="true"]')
            editor.clear()
            editor.send_keys(f"{item['title']}\n\n{item['description']}")
        except Exception:
            print("  ⚠ 未找到文本编辑器，请手动填写标题")

        print("  ✓ 请检查内容后手动点击发布")
        return True
    except Exception as e:
        print(f"  ✗ 抖音上传失败: {e}")
        return False


def auto_publish(publish_queue, platforms=None):
    """全自动发布模式（Selenium）"""
    if not check_selenium():
        print("  → 回退到半自动模式")
        return semi_auto_publish(publish_queue, platforms)

    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    if platforms is None:
        platforms = ["douyin"]

    chrome_options = Options()
    chrome_options.add_argument("--user-data-dir=./browser_data")
    chrome_options.add_argument("--no-sandbox")

    print("=== 自动发布模式 ===\n")

    for platform in platforms:
        print(f"\n{'='*40}\n平台: {platform}\n{'='*40}")
        driver = webdriver.Chrome(options=chrome_options)
        try:
            for i, item in enumerate(publish_queue):
                print(f"\n--- 视频 {i+1}/{len(publish_queue)}: {item['title']} ---")
                if platform == "douyin":
                    _selenium_upload_douyin(item, driver)
                else:
                    print(f"  ⚠ {platform} 暂不支持全自动，请用半自动模式")
                if i < len(publish_queue) - 1:
                    time.sleep(10)
        finally:
            driver.quit()

    print("\n✓ 自动发布流程完成！")


# ============================================================
# 发布入口
# ============================================================

def publish_all(queue_file, mode="package", config_path="config.json"):
    """
    发布入口
    
    Args:
        queue_file: 发布队列 JSON 文件路径
        mode: "package"(素材包) | "semi"(半自动) | "auto"(全自动)
        config_path: 配置文件路径
    """
    config = load_config(config_path)
    queue = load_publish_queue(queue_file)

    if not queue:
        print("发布队列为空。")
        return

    platforms = config.get("platforms", ["douyin", "shipinhao", "xiaohongshu"])
    print(f"发布队列: {len(queue)} 条视频")
    print(f"目标平台: {', '.join(platforms)}")
    print(f"发布模式: {mode}\n")

    if mode == "package":
        all_content = prepare_all_platforms(queue, config)
        package_dir = create_publish_package(all_content, config["paths"]["publish_queue"])
        print(f"\n发布总览: {package_dir}/发布总览.html")
        answer = input("\n是否打开各平台创作者中心？(y/n): ").strip().lower()
        if answer == "y":
            for p in platforms:
                open_creator_page(p)

    elif mode == "semi":
        semi_auto_publish(queue, platforms)

    elif mode == "auto":
        auto_publish(queue, platforms)

    else:
        print(f"未知模式: {mode}")


if __name__ == "__main__":
    queue_file = sys.argv[1] if len(sys.argv) > 1 else None
    mode = sys.argv[2] if len(sys.argv) > 2 else "package"

    if not queue_file:
        publish_dir = Path("publish_queue")
        if publish_dir.exists():
            queue_files = sorted(publish_dir.glob("publish_*.json"))
            if queue_files:
                queue_file = str(queue_files[-1])
                print(f"使用最新发布队列: {queue_file}")
            else:
                print("没有找到发布队列。请先运行 pipeline.py 生成视频。")
                sys.exit(0)
        else:
            print("没有找到发布队列目录。请先运行 pipeline.py 生成视频。")
            sys.exit(0)

    publish_all(queue_file, mode=mode)
