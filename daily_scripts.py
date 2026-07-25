"""
daily_scripts.py - 每日脚本生成任务
自动从单词库中选取未完成的单词，生成10条脚本，按分类存放
"""

import json
import sys
import os
from pathlib import Path

# Windows 控制台编码修复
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
    generate_script,
)
from trending_search import get_trending_references

PROGRESS_FILE = "progress.json"
DAILY_COUNT = 10


def load_progress():
    if Path(PROGRESS_FILE).exists():
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"completed_words": [], "last_run": None, "total_scripts": 0, "total_videos": 0}


def save_progress(progress):
    import time
    progress["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)


def get_next_words(words_bank, progress, count):
    """获取下一批待处理的单词，优先选 easy 难度的"""
    completed = set(progress.get("completed_words", []))
    remaining = [w for w in words_bank if w["word"] not in completed]
    # 优先 easy，再 medium
    easy = [w for w in remaining if w.get("difficulty") == "easy"]
    medium = [w for w in remaining if w.get("difficulty") == "medium"]
    ordered = easy + medium
    return ordered[:count]


def save_script_by_category(script, category):
    """按分类保存脚本"""
    scripts_dir = Path("scripts") / category
    scripts_dir.mkdir(parents=True, exist_ok=True)
    
    ep_num = script.get("episode_number", 0)
    word = script.get("_source_word", script.get("word", "unknown"))
    script_file = scripts_dir / f"ep{ep_num:03d}_{word}.json"
    
    with open(script_file, "w", encoding="utf-8") as f:
        json.dump(script, f, ensure_ascii=False, indent=2)
    
    return str(script_file)


def run_daily_task():
    """执行每日脚本生成任务"""
    config = load_config()
    words = load_words_bank(config["paths"]["words_bank"])
    system_prompt = load_system_prompt(config["paths"]["prompts_dir"])
    progress = load_progress()

    next_words = get_next_words(words, progress, DAILY_COUNT)

    if not next_words:
        print("所有单词的脚本已生成完毕！")
        return

    start_ep = progress["total_scripts"] + 1

    print(f"=== 每日脚本生成任务 ===")
    print(f"单词库: {len(words)} 个 | 已完成: {len(progress['completed_words'])} 个")
    print(f"本次生成: {len(next_words)} 条脚本 (EP{start_ep:03d} 起)")
    print()

    # ── 爆款素材搜索 ──
    print("--- 搜索爆款素材参考 ---")
    trending_refs = None
    try:
        trending_refs = get_trending_references(max_items=10, use_cache=True)
        if trending_refs:
            print(f"  已获取爆款参考素材")
        else:
            print(f"  未获取到爆款素材，将使用默认模式")
    except Exception as e:
        print(f"  爆款素材搜索异常: {e}，跳过")
    print()

    success_count = 0
    for i, word_entry in enumerate(next_words):
        ep_num = start_ep + i
        category = word_entry.get("category", "日常趣味")

        print(f"[{i+1}/{len(next_words)}] {word_entry['word']} ({category})")
        script = generate_script(
            word_entry, system_prompt, config,
            episode_number=ep_num,
            trending_refs=trending_refs,
        )
        
        if script:
            file_path = save_script_by_category(script, category)
            print(f"  -> 已保存: {file_path}")
            
            # 更新进度
            if word_entry["word"] not in progress["completed_words"]:
                progress["completed_words"].append(word_entry["word"])
            success_count += 1
        else:
            print(f"  -> 生成失败")
    
    progress["total_scripts"] += success_count
    save_progress(progress)
    
    print(f"\n=== 完成: {success_count}/{len(next_words)} 条脚本 ===")
    
    # 输出分类统计
    categories = {}
    for word_entry in next_words:
        cat = word_entry.get("category", "日常趣味")
        categories[cat] = categories.get(cat, 0) + 1
    
    if categories:
        print("\n分类统计:")
        for cat, count in sorted(categories.items(), key=lambda x: -x[1]):
            print(f"  {cat}: {count} 条")


if __name__ == "__main__":
    run_daily_task()
