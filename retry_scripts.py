"""批量重刷失败的脚本，带重试机制"""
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

import requests
from script_writer import load_config, load_system_prompt, load_words_bank

FAILED_EPS = [20, 28, 32, 38, 39, 44, 45, 54, 55, 57, 59]
MAX_RETRIES = 3


def generate_with_retry(word_entry, system_prompt, config, ep_num):
    model = config["script_model"]
    api_key = config["script_api_key"]
    api_base = config["script_api_base"]

    user_prompt = (
        f"请为以下英语单词创作一个10秒儿童动画短视频脚本：\n\n"
        f"单词：{word_entry['word']}\n"
        f"音标：{word_entry['phonetic']}\n"
        f"中文含义：{word_entry['meaning']}\n"
        f"谐音：{word_entry.get('homophone', '')}\n\n"
        f"当前集数编号：{ep_num}\n\n"
        f"请严格按照系统提示词中的JSON格式输出。"
    )

    url = f"{api_base.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.85,
        "top_p": 0.9,
        "max_tokens": 2000,
    }

    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=120)
            content = resp.json()["choices"][0]["message"]["content"].strip()
            if content.startswith("```json"):
                content = content[7:]
            if content.startswith("```"):
                content = content[3:]
            if content.endswith("```"):
                content = content[:-3]
            content = content.strip()

            script = json.loads(content)
            script["episode_number"] = ep_num
            script["_source_word"] = word_entry["word"]
            return script
        except json.JSONDecodeError as e:
            if attempt < MAX_RETRIES - 1:
                print(f"(retry{attempt+1})", end=" ", flush=True)
                time.sleep(2)
                continue
            print(f"JSON错误: {e}", end=" ", flush=True)
            return None
        except Exception as e:
            print(f"异常: {e}", end=" ", flush=True)
            return None
    return None


def main():
    config = load_config()
    system_prompt = load_system_prompt(config["paths"]["prompts_dir"])
    words = load_words_bank(config["paths"]["words_bank"])

    print(f"=== 重试 {len(FAILED_EPS)} 个失败脚本 ===\n")
    success = 0
    fail_list = []

    for ep_num in FAILED_EPS:
        word_entry = words[ep_num - 1]
        category = word_entry.get("category", "日常趣味")
        word = word_entry["word"]

        print(f"EP{ep_num:03d} {word} ({category})...", end=" ", flush=True)

        script = generate_with_retry(word_entry, system_prompt, config, ep_num)

        if script:
            scripts_dir = Path("scripts") / category
            scripts_dir.mkdir(parents=True, exist_ok=True)
            script_file = scripts_dir / f"ep{ep_num:03d}_{word}.json"
            with open(script_file, "w", encoding="utf-8") as f:
                json.dump(script, f, ensure_ascii=False, indent=2)
            print("OK")
            success += 1
        else:
            print("FAIL")
            fail_list.append(ep_num)

        time.sleep(1)

    print(f"\n=== 重试完成: {success}成功 / {len(FAILED_EPS)-success}失败 ===")
    if fail_list:
        print(f"仍然失败的EP: {fail_list}")


if __name__ == "__main__":
    main()
