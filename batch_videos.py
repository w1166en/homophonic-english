"""批量生成视频 - 从已有脚本中选取未生成视频的"""
import json
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from video_generator import generate_video, load_config


def get_pending_videos(scripts_dir="scripts", videos_dir="videos"):
    """获取有待生成视频的脚本"""
    scripts_path = Path(scripts_dir)
    videos_path = Path(videos_dir)
    pending = []

    for script_file in sorted(scripts_path.rglob("ep*.json")):
        with open(script_file, "r", encoding="utf-8") as f:
            script = json.load(f)

        ep_num = script.get("episode_number", 0)
        word = script.get("_source_word", script.get("word", "unknown"))
        video_name = f"ep{ep_num:03d}_{word}.mp4"
        video_path = videos_path / video_name

        if not video_path.exists():
            # 只选有两段式 prompt 的新模板脚本
            if script.get("video_prompt_part1") and script.get("video_prompt_part2"):
                script["_script_file"] = str(script_file)
                pending.append(script)

    return pending


def main():
    config = load_config()
    pending = get_pending_videos()

    if not pending:
        print("没有待生成的视频")
        return

    # 本次只生成5个
    batch = pending[:5]
    print(f"=== 视频生成批次 ===")
    print(f"待生成总数: {len(pending)} | 本次生成: {len(batch)}")
    for s in batch:
        print(f"  EP{s['episode_number']:03d} {s['_source_word']} ({s.get('title','')})")
    print()

    success = 0
    for i, script in enumerate(batch):
        ep_num = script["episode_number"]
        word = script["_source_word"]
        print(f"\n{'='*40}")
        print(f"[{i+1}/{len(batch)}] EP{ep_num:03d} {word}")
        print(f"{'='*40}")

        video_path = generate_video(script, config)
        if video_path:
            print(f"  >>> 成功: {video_path}")
            success += 1
        else:
            print(f"  >>> 失败!")

    print(f"\n{'='*40}")
    print(f"=== 批次完成: {success}/{len(batch)} 成功 ===")
    if len(pending) > len(batch):
        print(f"还剩 {len(pending) - len(batch)} 个待生成")


if __name__ == "__main__":
    main()
