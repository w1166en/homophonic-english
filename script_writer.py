"""
script_writer.py - 编剧智能体
用大模型生成谐音英语短视频脚本
"""

import json
import os
import sys
import requests
from pathlib import Path
from http import HTTPStatus

import dashscope
from dashscope import Generation

from trending_search import get_trending_references


def load_config(config_path="config.json"):
    """加载全局配置"""
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_system_prompt(prompts_dir="prompts"):
    """加载编剧智能体的系统提示词"""
    prompt_file = Path(prompts_dir) / "script_writer_prompt.md"
    with open(prompt_file, "r", encoding="utf-8") as f:
        return f.read()


def load_words_bank(words_path="words_bank.json"):
    """加载单词库"""
    with open(words_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _call_openai_compatible(api_key, api_base, model, messages):
    """调用 OpenAI 兼容 API（DeepSeek 等）"""
    url = f"{api_base.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.85,
        "top_p": 0.9,
        "max_tokens": 2000,
    }
    
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return content
    except Exception as e:
        print(f"  ✗ API调用失败: {e}")
        return None


def _call_dashscope(api_key, model, messages):
    """调用 DashScope Generation API（Qwen 等）"""
    response = Generation.call(
        api_key=api_key,
        model=model,
        messages=messages,
        result_format="message",
        temperature=0.85,
        top_p=0.9,
        max_tokens=2000,
    )
    
    if response.status_code != HTTPStatus.OK:
        print(f"  ✗ API调用失败: {response.code} - {response.message}")
        return None
    
    return response.output.choices[0].message.content


def generate_script(word_entry, system_prompt, config, episode_number=1, trending_refs=None):
    """
    为单个单词生成脚本（支持 DeepSeek / OpenAI兼容API / DashScope）

    Args:
        word_entry: 单词条目 dict，包含 word, phonetic, meaning, homophone 等
        system_prompt: 编剧智能体系统提示词
        config: 全局配置
        episode_number: 集数编号
        trending_refs: 爆款素材参考文本（可选，由 trending_search 模块提供）

    Returns:
        dict: 生成的脚本，包含 video_prompt, voiceover, title 等
    """
    model = config["script_model"]

    # 构建用户提示词
    user_prompt = f"""请为以下英语单词创作一个10秒儿童动画短视频脚本：

单词：{word_entry['word']}
音标：{word_entry['phonetic']}
中文含义：{word_entry['meaning']}
谐音：{word_entry.get('homophone', '请根据发音自行创作')}

当前集数编号：{episode_number}"""

    # 注入爆款素材参考（如果有）
    if trending_refs:
        user_prompt += f"""

{trending_refs}

请参考以上爆款素材的创意风格和表现手法，但不要直接抄袭。结合当前单词的特点，创作出有差异化、更有记忆点的内容。"""

    user_prompt += "\n\n请严格按照系统提示词中的JSON格式输出。"

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    
    print(f"  → 正在为 [{word_entry['word']}] 生成脚本...")
    
    # 优先使用 OpenAI 兼容 API（DeepSeek 等）
    api_key = config.get("script_api_key", "")
    api_base = config.get("script_api_base", "")
    
    if api_key and api_base:
        content = _call_openai_compatible(api_key, api_base, model, messages)
    else:
        # 回退到 DashScope Generation API
        content = _call_dashscope(config["dashscope_api_key"], model, messages)
    
    if content is None:
        return None
    
    # 解析JSON（处理markdown代码块包裹）
    content = content.strip()
    if content.startswith("```json"):
        content = content[7:]
    if content.startswith("```"):
        content = content[3:]
    if content.endswith("```"):
        content = content[:-3]
    content = content.strip()
    
    try:
        script = json.loads(content)
        script["episode_number"] = episode_number
        # 确保来源信息
        script["_source_word"] = word_entry["word"]
        print(f"  ✓ 脚本生成成功: {script.get('title', word_entry['word'])}")
        return script
    except json.JSONDecodeError as e:
        print(f"  ✗ JSON解析失败: {e}")
        print(f"    原始输出: {content[:200]}...")
        return None


def generate_scripts_for_batch(words, config, start_episode=1, max_count=None, trending_refs=None):
    """
    批量生成脚本

    Args:
        words: 单词列表
        config: 全局配置
        start_episode: 起始集数
        max_count: 最大生成数量（None=全部）
        trending_refs: 爆款素材参考文本（可选）

    Returns:
        list[dict]: 生成的脚本列表
    """
    system_prompt = load_system_prompt(config["paths"]["prompts_dir"])
    scripts_dir = Path(config["paths"]["scripts_dir"])
    scripts_dir.mkdir(parents=True, exist_ok=True)

    if max_count:
        words = words[:max_count]

    scripts = []
    for i, word in enumerate(words):
        ep_num = start_episode + i
        script = generate_script(word, system_prompt, config, episode_number=ep_num, trending_refs=trending_refs)
        
        if script:
            scripts.append(script)
            # 保存单个脚本文件
            script_file = scripts_dir / f"ep{ep_num:03d}_{word['word']}.json"
            with open(script_file, "w", encoding="utf-8") as f:
                json.dump(script, f, ensure_ascii=False, indent=2)
            print(f"  → 已保存: {script_file}")
    
    # 保存批次汇总
    batch_file = scripts_dir / f"batch_ep{start_episode:03d}_ep{start_episode + len(scripts) - 1:03d}.json"
    with open(batch_file, "w", encoding="utf-8") as f:
        json.dump(scripts, f, ensure_ascii=False, indent=2)
    print(f"\n✓ 批次汇总已保存: {batch_file}")
    
    return scripts


def get_pending_scripts(scripts_dir="scripts"):
    """获取已生成但尚未制作视频的脚本"""
    scripts_path = Path(scripts_dir)
    pending = []
    
    for script_file in sorted(scripts_path.glob("ep*.json")):
        with open(script_file, "r", encoding="utf-8") as f:
            script = json.load(f)
        
        # 检查是否已有对应视频
        video_name = script_file.stem + ".mp4"
        video_path = Path("videos") / video_name
        if not video_path.exists():
            script["_script_file"] = str(script_file)
            pending.append(script)
    
    return pending


if __name__ == "__main__":
    # 独立运行：从单词库生成脚本
    config = load_config()
    words = load_words_bank(config["paths"]["words_bank"])
    
    # 默认生成5个（匹配每日免费额度）
    max_count = int(sys.argv[1]) if len(sys.argv) > 1 else config["daily_video_limit"]
    
    print(f"=== 编剧智能体启动 ===")
    print(f"单词库: {len(words)} 个单词")
    print(f"本次生成: {min(max_count, len(words))} 个脚本\n")
    
    scripts = generate_scripts_for_batch(words, config, max_count=max_count)
    print(f"\n=== 完成: {len(scripts)}/{max_count} 个脚本生成成功 ===")
