"""
pipeline.py - 谐音英语视频全自动管线 主控脚本

用法:
    python pipeline.py                    # 全流程：脚本→视频→发布素材包
    python pipeline.py --step scripts     # 仅生成脚本
    python pipeline.py --step videos      # 仅生成视频（基于已有脚本）
    python pipeline.py --step publish     # 仅准备发布素材包
    python pipeline.py --count 3          # 本次处理3个单词
    python pipeline.py --test             # 测试模式（1个单词，不生成视频）
    python pipeline.py --status           # 查看当前进度
"""

import argparse
import json
import sys
import time
from pathlib import Path

# Windows 控制台 UTF-8 编码修复（避免 emoji 等 Unicode 字符报错）
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from script_writer import (
    load_config,
    load_system_prompt,
    load_words_bank,
    generate_scripts_for_batch,
    get_pending_scripts,
)
from video_generator import (
    batch_generate_videos,
    prepare_publish_queue,
)
from publisher import (
    load_publish_queue,
    prepare_all_platforms,
    create_publish_package,
)
from voice import (
    process_video_with_voice,
)


# ============================================================
# 进度追踪
# ============================================================

PROGRESS_FILE = "progress.json"


def load_progress():
    """加载进度追踪"""
    if Path(PROGRESS_FILE).exists():
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"completed_words": [], "last_run": None, "total_scripts": 0, "total_videos": 0}


def save_progress(progress):
    """保存进度"""
    progress["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)


def get_next_words(words_bank, progress, count):
    """获取下一批待处理的单词（跳过已完成的）"""
    completed = set(progress.get("completed_words", []))
    remaining = [w for w in words_bank if w["word"] not in completed]
    return remaining[:count]


# ============================================================
# 管线步骤
# ============================================================

def step_scripts(config, count):
    """步骤1：生成脚本"""
    print("\n" + "=" * 60)
    print("  STEP 1: 编剧智能体 - 生成脚本")
    print("=" * 60)

    progress = load_progress()
    words = load_words_bank(config["paths"]["words_bank"])
    next_words = get_next_words(words, progress, count)

    if not next_words:
        print("\n✓ 所有单词的脚本已生成！")
        return []

    start_ep = progress["total_scripts"] + 1
    print(f"\n单词库: {len(words)} 个 | 已完成: {len(progress['completed_words'])} 个")
    print(f"本次生成: {len(next_words)} 个脚本 (EP{start_ep:03d} 起)\n")

    scripts = generate_scripts_for_batch(next_words, config, start_episode=start_ep, max_count=count)

    # 更新进度
    for script in scripts:
        word = script.get("_source_word", "")
        if word and word not in progress["completed_words"]:
            progress["completed_words"].append(word)
    progress["total_scripts"] += len(scripts)
    save_progress(progress)

    print(f"\n✓ 脚本生成完成: {len(scripts)} 个")
    return scripts


def step_videos(config):
    """步骤2：生成视频"""
    print("\n" + "=" * 60)
    print("  STEP 2: 视频生成 - 通义万相")
    print("=" * 60)

    pending = get_pending_scripts(config["paths"]["scripts_dir"])
    if not pending:
        print("\n✓ 没有待生成的视频！所有脚本都已有对应视频。")
        return []

    daily_limit = config.get("daily_video_limit", 5)
    batch = pending[:daily_limit]

    print(f"\n待生成: {len(pending)} 个 | 本次生成: {len(batch)} 个（每日上限 {daily_limit}）\n")

    # 检查 API 配置
    api_key = config.get("dashscope_api_key", "")
    workspace_id = config.get("workspace_id", "")
    if not api_key or api_key == "sk-your-key-here":
        print("✗ 请先在 config.json 中配置 dashscope_api_key")
        print("  获取方式: https://dashscope.console.aliyun.com/apiKey")
        return []
    if not workspace_id or workspace_id == "your-workspace-id":
        print("⚠ 未配置 workspace_id，万相2.7可能需要此参数")
        print("  获取方式: https://bailian.console.aliyun.com → 业务空间ID")
        print("  如果视频生成失败，请配置此参数后重试\n")

    results = batch_generate_videos(batch, config)
    success_count = sum(1 for r in results if r["success"])

    # 更新进度
    progress = load_progress()
    progress["total_videos"] += success_count
    save_progress(progress)

    print(f"\n✓ 视频生成完成: {success_count}/{len(results)} 个")

    if success_count > 0:
        queue = prepare_publish_queue(results, config)
        return queue

    return []


def step_voice(config):
    """步骤3：为视频添加配音"""
    print("\n" + "=" * 60)
    print("  STEP 3: 语音合成 - CosyVoice 配音")
    print("=" * 60)

    videos_dir = Path(config["paths"]["videos_dir"])
    scripts_dir = Path(config["paths"]["scripts_dir"])

    # 找所有无声视频（排除已有配音的）
    silent_videos = []
    for video_file in sorted(videos_dir.glob("ep*.mp4")):
        if "_voiced" in video_file.stem or "_voice" in video_file.stem:
            continue
        silent_videos.append(video_file)

    if not silent_videos:
        print("\n✓ 所有视频都已有配音！")
        return

    print(f"\n待配音: {len(silent_videos)} 个视频\n")

    voiced_count = 0
    for video_file in silent_videos:
        # 找对应脚本
        script_file = scripts_dir / (video_file.stem + ".json")
        if not script_file.exists():
            print(f"  ⚠ 跳过 {video_file.name}（无对应脚本）")
            continue

        with open(script_file, "r", encoding="utf-8") as f:
            script = json.load(f)

        result = process_video_with_voice(script, str(video_file), config)
        if "_voiced" in result:
            voiced_count += 1

    print(f"\n✓ 配音完成: {voiced_count}/{len(silent_videos)} 个")


def step_publish(config):
    """步骤4：准备发布素材包"""
    print("\n" + "=" * 60)
    print("  STEP 4: 发布准备 - 生成素材包")
    print("=" * 60)

    publish_dir = Path(config["paths"]["publish_queue"])
    queue_files = sorted(publish_dir.glob("publish_*.json"), reverse=True)

    if not queue_files:
        print("\n✗ 没有找到发布队列。请先运行视频生成步骤。")
        return

    queue_file = queue_files[0]
    print(f"\n使用发布队列: {queue_file}")

    queue = load_publish_queue(str(queue_file))
    all_content = prepare_all_platforms(queue, config)
    package_dir = create_publish_package(all_content, config["paths"]["publish_queue"])

    print(f"\n✓ 发布素材包已就绪！")
    print(f"  打开总览: {package_dir}/发布总览.html")


def run_status(config):
    """查看当前管线进度"""
    progress = load_progress()
    words = load_words_bank(config["paths"]["words_bank"])
    pending_scripts = get_pending_scripts(config["paths"]["scripts_dir"])

    publish_dir = Path(config["paths"]["publish_queue"])
    queue_files = sorted(publish_dir.glob("publish_*.json"), reverse=True)

    print("\n" + "=" * 60)
    print("  📊 管线进度总览")
    print("=" * 60)
    print(f"\n  单词库:     {len(words)} 个单词")
    print(f"  已生成脚本: {progress['total_scripts']} 个")
    print(f"  已生成视频: {progress['total_videos']} 个")
    print(f"  待生成视频: {len(pending_scripts)} 个脚本")
    print(f"  发布队列:   {len(queue_files)} 批")
    print(f"  上次运行:   {progress.get('last_run', '从未运行')}")

    if progress.get("completed_words"):
        print(f"\n  已完成的单词:")
        for w in progress["completed_words"][-10:]:
            print(f"    • {w}")
        if len(progress["completed_words"]) > 10:
            print(f"    ... 还有 {len(progress['completed_words']) - 10} 个")


def run_test(config):
    """测试模式：只验证脚本生成（不调用视频API）"""
    print("\n" + "=" * 60)
    print("  🧪 测试模式")
    print("=" * 60)

    words = load_words_bank(config["paths"]["words_bank"])
    if not words:
        print("✗ 单词库为空！")
        return

    test_word = words[0]
    print(f"\n测试单词: {test_word['word']} ({test_word.get('homophone', '?')})")

    # 测试脚本生成
    system_prompt = load_system_prompt(config["paths"]["prompts_dir"])

    from script_writer import generate_script
    script = generate_script(test_word, system_prompt, config, episode_number=0)

    if script:
        print(f"\n✓ 脚本生成测试通过！")
        print(f"  标题: {script.get('title', 'N/A')}")
        print(f"  视频提示词: {script.get('video_prompt', 'N/A')[:100]}...")
        print(f"  配音: {script.get('voiceover', {}).get('main', 'N/A')}")

        # 保存测试输出
        test_file = Path(config["paths"]["scripts_dir"]) / "_test_output.json"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        with open(test_file, "w", encoding="utf-8") as f:
            json.dump(script, f, ensure_ascii=False, indent=2)
        print(f"\n  测试输出: {test_file}")
    else:
        print("\n✗ 脚本生成失败，请检查 config.json 中的 dashscope_api_key")


# ============================================================
# 全流程
# ============================================================

def run_full_pipeline(config, count):
    """运行完整管线"""
    print("\n" + "=" * 60)
    print("  🎬 谐音英语视频全自动管线")
    print("=" * 60)

    # Step 1: 脚本
    scripts = step_scripts(config, count)
    if not scripts:
        print("\n⚠ 没有新脚本生成，跳过后续步骤。")
        return

    # Step 2: 视频
    print("\n⏳ 等待3秒后开始视频生成...")
    time.sleep(3)
    queue = step_videos(config)

    if not queue:
        print("\n⚠ 没有视频生成成功，跳过后续步骤。")
        return

    # Step 3: 配音
    print("\n⏳ 等待2秒后开始配音...")
    time.sleep(2)
    step_voice(config)

    # Step 4: 发布
    print("\n⏳ 等待2秒后准备发布素材...")
    time.sleep(2)
    step_publish(config)

    print("\n" + "=" * 60)
    print("  🎉 全流程完成！")
    print("=" * 60)


# ============================================================
# CLI 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="谐音英语视频全自动管线",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python pipeline.py                    全流程运行
  python pipeline.py --step scripts     仅生成脚本
  python pipeline.py --step videos      仅生成视频
  python pipeline.py --step voice       仅生成配音并合并
  python pipeline.py --step publish     仅准备发布
  python pipeline.py --count 3          本次处理3个单词
  python pipeline.py --test             测试模式
  python pipeline.py --status           查看进度
        """,
    )
    parser.add_argument(
        "--step",
        choices=["scripts", "videos", "voice", "publish"],
        help="只运行指定步骤（默认全流程）",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=5,
        help="本次处理的单词数量（默认5，匹配每日免费额度）",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="测试模式（只生成1个脚本，不调用视频API）",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="查看管线进度",
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="配置文件路径（默认 config.json）",
    )

    args = parser.parse_args()
    config = load_config(args.config)

    if args.status:
        run_status(config)
    elif args.test:
        run_test(config)
    elif args.step == "scripts":
        step_scripts(config, args.count)
    elif args.step == "videos":
        step_videos(config)
    elif args.step == "voice":
        step_voice(config)
    elif args.step == "publish":
        step_publish(config)
    else:
        run_full_pipeline(config, args.count)


if __name__ == "__main__":
    main()
