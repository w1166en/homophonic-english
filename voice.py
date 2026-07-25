"""
voice.py - 语音合成 + 音视频合并模块
1. 用 DashScope CosyVoice 生成配音
2. 用 moviepy 将配音合并到视频
"""

import json
import os
import sys
import time
from pathlib import Path

# Windows 控制台编码修复
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def load_config(config_path="config.json"):
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# TTS 语音合成
# ============================================================

# CosyVoice 可用的中文音色（适合儿童内容）
VOICE_OPTIONS = {
    "child_female": "longxiaochun",    # 龙小淳 - 温柔女声
    "child_male": "longxiaoxia",       # 龙小夏 - 活泼男声
    "narrator": "longlaotie",          # 龙老铁 - 东北风味讲述
    "cute": "longshu",                 # 龙书 - 可爱风格
    "default": "longxiaochun",         # 默认：温柔女声
}


def synthesize_voice(text, output_path, api_key, voice="longxiaochun"):
    """
    用 CosyVoice 合成语音
    
    Args:
        text: 要合成的文本
        output_path: 输出音频文件路径 (.mp3)
        api_key: DashScope API Key
        voice: 音色名称
    
    Returns:
        str: 音频文件路径，失败返回 None
    """
    import dashscope
    from dashscope.audio.tts_v2 import SpeechSynthesizer

    # 设置 API Key（CosyVoice 需要）
    dashscope.api_key = api_key

    print(f"  → TTS合成: \"{text[:30]}...\" (音色: {voice})")

    try:
        synthesizer = SpeechSynthesizer(
            model="cosyvoice-v1",
            voice=voice,
            format=dashscope.audio.tts_v2.AudioFormat.MP3_22050HZ_MONO_256KBPS,
        )
        audio_data = synthesizer.call(text)

        if audio_data:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, "wb") as f:
                f.write(audio_data)
            size_kb = os.path.getsize(output_path) / 1024
            print(f"  ✓ 语音合成完成: {output_path} ({size_kb:.1f} KB)")
            return str(output_path)
        else:
            print(f"  ✗ TTS返回空数据")
            return None

    except Exception as e:
        print(f"  ✗ TTS合成失败: {e}")
        # 如果 CosyVoice 不可用，尝试备用方案
        return _synthesize_fallback(text, output_path, api_key)


def _synthesize_fallback(text, output_path, api_key):
    """
    备用 TTS 方案：使用 sambert 模型
    """
    try:
        import dashscope
        from dashscope import SpeechSynthesizer as LegacyTTS

        print(f"  → 尝试备用TTS (sambert)...")
        result = LegacyTTS.call(
            model="sambert-zhichu-v1",
            text=text,
            sample_rate=22050,
            format="mp3",
            api_key=api_key,
        )

        if result.get_audio_data():
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, "wb") as f:
                f.write(result.get_audio_data())
            print(f"  ✓ 备用TTS成功: {output_path}")
            return str(output_path)
        else:
            print(f"  ✗ 备用TTS也失败")
            return None

    except Exception as e:
        print(f"  ✗ 备用TTS异常: {e}")
        return None


def generate_voiceover(script, config):
    """
    为脚本生成完整配音（将 hook + main + cta 拼接合成）
    
    Args:
        script: 脚本 dict，包含 voiceover 字段
        config: 全局配置
    
    Returns:
        str: 配音音频文件路径，失败返回 None
    """
    api_key = config["dashscope_api_key"]
    voiceover = script.get("voiceover", {})

    if not voiceover:
        print("  ✗ 脚本中没有 voiceover 数据")
        return None

    # 拼接配音台词
    hook = voiceover.get("hook", "")
    main = voiceover.get("main", "")
    cta = voiceover.get("cta", "")
    full_text = f"{hook} {main} {cta}"

    # 输出路径
    ep_num = script.get("episode_number", 0)
    word = script.get("_source_word", script.get("word", "unknown"))
    audio_dir = Path(config.get("paths", {}).get("videos_dir", "videos"))
    audio_dir.mkdir(parents=True, exist_ok=True)
    audio_path = audio_dir / f"ep{ep_num:03d}_{word}_voice.mp3"

    # 选择音色（可在 config 中配置）
    voice = config.get("tts_voice", VOICE_OPTIONS["default"])

    return synthesize_voice(full_text, str(audio_path), api_key, voice=voice)


# ============================================================
# 音视频合并
# ============================================================

def merge_audio_video(video_path, audio_path, output_path=None):
    """
    将配音合并到视频中
    
    Args:
        video_path: 视频文件路径
        audio_path: 音频文件路径
        output_path: 输出文件路径（默认覆盖原视频文件名加 _voiced 后缀）
    
    Returns:
        str: 合并后的视频路径，失败返回 None
    """
    try:
        from moviepy.editor import VideoFileClip, AudioFileClip

        print(f"  → 合并音视频...")

        video = VideoFileClip(video_path)
        audio = AudioFileClip(audio_path)

        # 如果音频比视频长，裁剪音频；如果短，视频后半段无声
        if audio.duration > video.duration:
            audio = audio.subclip(0, video.duration)

        # 设置视频的音频为配音
        final_video = video.set_audio(audio)

        if output_path is None:
            stem = Path(video_path).stem
            parent = Path(video_path).parent
            output_path = str(parent / f"{stem}_voiced.mp4")

        final_video.write_videofile(
            output_path,
            codec="libx264",
            audio_codec="aac",
            logger=None,  # 安静模式
        )

        # 清理
        video.close()
        audio.close()

        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        print(f"  ✓ 合并完成: {output_path} ({size_mb:.1f} MB)")
        return output_path

    except Exception as e:
        print(f"  ✗ 音视频合并失败: {e}")
        return None


def process_video_with_voice(script, video_path, config):
    """
    完整流程：生成配音 → 合并到视频
    
    Args:
        script: 脚本 dict
        video_path: 原始无声视频路径
        config: 全局配置
    
    Returns:
        str: 带配音视频的路径，失败返回原始视频路径
    """
    word = script.get("_source_word", script.get("word", "unknown"))
    ep_num = script.get("episode_number", 0)
    print(f"\n--- 配音处理: [{word}] (EP{ep_num:03d}) ---")

    # Step 1: 生成配音
    audio_path = generate_voiceover(script, config)
    if not audio_path:
        print("  ⚠ 配音生成失败，返回无声视频")
        return video_path

    # Step 2: 合并
    output_path = video_path.replace(".mp4", "_voiced.mp4")
    result = merge_audio_video(video_path, audio_path, output_path)

    if result:
        return result
    else:
        print("  ⚠ 合并失败，返回无声视频")
        return video_path


# ============================================================
# 入口
# ============================================================

if __name__ == "__main__":
    # 独立运行：为已有视频添加配音
    config = load_config()

    videos_dir = Path(config["paths"]["videos_dir"])
    scripts_dir = Path(config["paths"]["scripts_dir"])

    # 找所有无声视频（没有 _voiced 后缀的）
    for video_file in sorted(videos_dir.glob("ep*.mp4")):
        if "_voiced" in video_file.stem:
            continue
        if "_voice" in video_file.stem:
            continue

        # 找对应脚本
        script_name = video_file.stem + ".json"
        script_file = scripts_dir / script_name
        if not script_file.exists():
            print(f"跳过 {video_file.name}（无对应脚本）")
            continue

        with open(script_file, "r", encoding="utf-8") as f:
            script = json.load(f)

        result = process_video_with_voice(script, str(video_file), config)
        print(f"  结果: {result}\n")
