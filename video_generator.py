"""
video_generator.py - 视频生成模块
支持双后端：DashScope(万相Wan) 和 Agnes AI(免费无限)
通过 config.json 的 video_backend 字段切换
"""

import json
import os
import sys
import time
import shutil
import requests
from http import HTTPStatus
from pathlib import Path

import dashscope
from dashscope import VideoSynthesis


def load_config(config_path="config.json"):
    """加载全局配置"""
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def setup_api(config):
    """配置API端点和密钥"""
    api_key = config["dashscope_api_key"]
    # 使用标准 DashScope 端点（默认即可，无需手动设置）
    # wan2.7 通过 model 参数自动路由
    return api_key


def submit_agnes_task(script, config, prompt_override=None):
    """
    向 Agnes AI 提交视频生成任务
    
    Args:
        script: 脚本 dict
        config: 全局配置
        prompt_override: 覆盖 script 中的 prompt（用于分段提交）
    
    Returns:
        str: task_id，失败返回 None
    """
    api_key = config["agnes_api_key"]
    base_url = config["agnes_api_base"]
    model = config["agnes_video_model"]
    
    url = f"{base_url}/v1/videos"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    
    # Agnes AI 支持的比例: 16:9, 9:16, 1:1, 4:3, 3:4
    ratio = config["video_defaults"].get("ratio", "9:16")
    ratio_size_map = {
        "9:16": {"width": 832, "height": 1472},
        "16:9": {"width": 1472, "height": 832},
        "1:1": {"width": 1024, "height": 1024},
        "4:3": {"width": 1152, "height": 768},
        "3:4": {"width": 768, "height": 1152},
    }
    size = ratio_size_map.get(ratio, ratio_size_map["9:16"])
    
    # 使用 override 或 script 中的 prompt
    prompt = prompt_override or script.get("video_prompt", "")
    
    # Agnes AI 最长支持5秒
    requested_seconds = config["video_defaults"].get("duration", 5)
    seconds = str(min(requested_seconds, 5))
    
    payload = {
        "model": model,
        "prompt": prompt,
        "negative_prompt": script.get("negative_prompt", ""),
        "seconds": seconds,
        "size": f"{size['width']}x{size['height']}",
    }
    
    word = script.get("_source_word", script.get("word", "unknown"))
    print(f"  → [Agnes AI] 提交任务: [{word}]")
    print(f"    模型: {model} | 尺寸: {payload['size']} | 时长: {payload['seconds']}s")
    
    resp = requests.post(url, json=payload, headers=headers, timeout=60)
    data = resp.json()
    
    if "task_id" in data:
        task_id = data["task_id"]
        print(f"  ✓ 任务已提交: task_id={task_id}")
        return task_id
    elif "id" in data:
        task_id = data["id"]
        print(f"  ✓ 任务已提交: task_id={task_id}")
        return task_id
    else:
        print(f"  ✗ 任务提交失败: {data}")
        return None


def poll_agnes_task(task_id, config, poll_interval=10, max_wait=600):
    """
    轮询 Agnes AI 任务状态直到完成
    
    Args:
        task_id: 任务ID
        config: 全局配置
        poll_interval: 轮询间隔（秒）
        max_wait: 最大等待时间（秒）
    
    Returns:
        str: 视频URL，失败返回 None
    """
    api_key = config["agnes_api_key"]
    base_url = config["agnes_api_base"]
    
    url = f"{base_url}/v1/videos/{task_id}"
    headers = {"Authorization": f"Bearer {api_key}"}
    
    start_time = time.time()
    while time.time() - start_time < max_wait:
        resp = requests.get(url, headers=headers, timeout=30)
        data = resp.json()
        
        status = data.get("status", "unknown")
        progress = data.get("progress", 0)
        
        if status == "completed":
            # 视频URL在 metadata.url 字段
            video_url = data.get("metadata", {}).get("url")
            if not video_url:
                # 备用：检查根级别是否有 video_url
                video_url = data.get("video_url")
            
            if video_url:
                print(f"  ✓ [Agnes AI] 任务完成: {task_id}")
                return video_url
            else:
                print(f"  ✗ [Agnes AI] 任务完成但未找到视频URL: {data}")
                return None
        elif status == "failed":
            reason = data.get("error", "unknown error")
            print(f"  ✗ [Agnes AI] 任务失败: {task_id} - {reason}")
            return None
        else:
            elapsed = int(time.time() - start_time)
            print(f"  ⏳ [Agnes AI] 等待中... ({elapsed}s, 进度: {progress}%, 状态: {status})")
            time.sleep(poll_interval)
    
    print(f"  ✗ [Agnes AI] 任务超时: {task_id}")
    return None


def concat_videos(clip_paths, output_path):
    """
    用 FFmpeg 将多个视频片段拼接成一个
    
    Args:
        clip_paths: 视频片段路径列表
        output_path: 输出路径
    
    Returns:
        str: 输出文件路径，失败返回 None
    """
    import subprocess
    
    # 在输出目录旁边创建 concat 列表文件（避免 Windows temp 文件权限问题）
    list_path = str(output_path).replace(".mp4", "_concat.txt")
    
    with open(list_path, "w", encoding="utf-8") as f:
        for p in clip_paths:
            # 使用绝对路径，避免 FFmpeg 相对目录解析问题
            abs_path = os.path.abspath(str(p)).replace("\\", "/")
            f.write(f"file '{abs_path}'\n")
    
    try:
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", list_path,
            "-c", "copy",
            str(output_path)
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode == 0:
            size_mb = os.path.getsize(output_path) / (1024 * 1024)
            print(f"  ✓ 拼接完成: {output_path} ({size_mb:.1f} MB)")
            return str(output_path)
        else:
            print(f"  ✗ FFmpeg 拼接失败: {result.stderr[-300:]}")
            return None
    except Exception as e:
        print(f"  ✗ FFmpeg 异常: {e}")
        return None
    finally:
        if os.path.exists(list_path):
            os.unlink(list_path)


def _download_clip(url, clip_path):
    """下载单个视频片段"""
    resp = requests.get(url, stream=True, timeout=120)
    resp.raise_for_status()
    with open(clip_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)
    size_mb = os.path.getsize(clip_path) / (1024 * 1024)
    print(f"  ✓ 片段下载: {clip_path} ({size_mb:.1f} MB)")
    return str(clip_path)


def generate_video_agnes(script, config):
    """
    通过 Agnes AI 生成视频
    支持两段拼接模式（video_prompt_part1 + part2）和单段兼容模式
    
    Args:
        script: 脚本 dict
        config: 全局配置
    
    Returns:
        str: 视频文件本地路径，失败返回 None
    """
    word = script.get("_source_word", script.get("word", "unknown"))
    ep_num = script.get("episode_number", 0)
    
    print(f"  → [Agnes AI] 正在生成视频: [{word}] (EP{ep_num:03d})")
    
    # 检查是否是两段模式
    part1_prompt = script.get("video_prompt_part1")
    part2_prompt = script.get("video_prompt_part2")
    
    if part1_prompt and part2_prompt:
        return _generate_agnes_two_parts(script, config, part1_prompt, part2_prompt)
    else:
        # 兼容旧格式：单段 video_prompt
        return _generate_agnes_single(script, config)


def _generate_agnes_single(script, config):
    """单段模式：生成一个5秒片段"""
    task_id = submit_agnes_task(script, config)
    if not task_id:
        return None
    
    video_url = poll_agnes_task(task_id, config)
    if not video_url:
        return None
    
    print(f"    下载链接: {video_url[:80]}...")
    return download_video(video_url, script, config)


def _generate_agnes_two_parts(script, config, prompt1, prompt2):
    """两段模式：分别生成两个5秒片段，然后FFmpeg拼接为10秒"""
    word = script.get("_source_word", script.get("word", "unknown"))
    ep_num = script.get("episode_number", 0)
    videos_dir = Path(config["paths"]["videos_dir"])
    videos_dir.mkdir(parents=True, exist_ok=True)
    
    clip_paths = []
    
    for i, prompt in enumerate([prompt1, prompt2], 1):
        print(f"\n  === 生成第 {i}/2 段 ===")
        
        # 提交任务
        task_id = submit_agnes_task(script, config, prompt_override=prompt)
        if not task_id:
            print(f"  ✗ 第 {i} 段提交失败")
            return None
        
        # 轮询等待
        video_url = poll_agnes_task(task_id, config)
        if not video_url:
            print(f"  ✗ 第 {i} 段生成失败")
            return None
        
        # 下载片段
        clip_path = videos_dir / f"ep{ep_num:03d}_{word}_part{i}.mp4"
        _download_clip(video_url, clip_path)
        clip_paths.append(str(clip_path))
    
    # 拼接两段
    print(f"\n  === 拼接两段 ===")
    final_path = videos_dir / f"ep{ep_num:03d}_{word}.mp4"
    result = concat_videos(clip_paths, final_path)
    
    if result:
        # 保存元数据
        meta = {
            "video_file": str(final_path),
            "clips": clip_paths,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "backend": "agnes_ai",
            "mode": "two_parts",
            "script": script,
        }
        meta_path = videos_dir / f"ep{ep_num:03d}_{word}_meta.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return str(final_path)
    
    return None


def generate_video(script, config):
    """
    根据脚本生成视频（自动路由到对应后端）
    
    Args:
        script: 脚本 dict，必须包含 video_prompt
        config: 全局配置
    
    Returns:
        str: 视频文件本地路径，失败返回 None
    """
    backend = config.get("video_backend", "dashscope")
    
    if backend == "agnes":
        return generate_video_agnes(script, config)
    
    # === DashScope (万相) 后端 ===
    api_key = setup_api(config)
    video_config = config["video_defaults"]
    model = config["video_model"]
    
    prompt = script["video_prompt"]
    negative_prompt = script.get("negative_prompt", "")
    
    word = script.get("_source_word", script.get("word", "unknown"))
    ep_num = script.get("episode_number", 0)
    
    print(f"  → 正在生成视频: [{word}] (EP{ep_num:03d})")
    print(f"    模型: {model} | 分辨率: {video_config['resolution']} | 时长: {video_config['duration']}s")
    
    try:
        rsp = VideoSynthesis.call(
            api_key=api_key,
            model=model,
            prompt=prompt,
            negative_prompt=negative_prompt if negative_prompt else None,
            resolution=video_config["resolution"],
            ratio=video_config["ratio"],
            duration=video_config["duration"],
            prompt_extend=video_config.get("prompt_extend", True),
            watermark=video_config.get("watermark", False),
        )
        
        if rsp.status_code == HTTPStatus.OK:
            video_url = rsp.output.video_url
            print(f"  ✓ 视频生成成功!")
            print(f"    下载链接: {video_url[:80]}...")
            
            # 下载视频到本地
            local_path = download_video(video_url, script, config)
            return local_path
        else:
            print(f"  ✗ 视频生成失败: {rsp.code} - {rsp.message}")
            return None
            
    except Exception as e:
        print(f"  ✗ 视频生成异常: {e}")
        return None


def download_video(video_url, script, config):
    """
    下载视频到本地
    
    Args:
        video_url: 视频URL（24小时有效）
        script: 脚本信息
        config: 全局配置
    
    Returns:
        str: 本地视频文件路径
    """
    videos_dir = Path(config["paths"]["videos_dir"])
    videos_dir.mkdir(parents=True, exist_ok=True)
    
    ep_num = script.get("episode_number", 0)
    word = script.get("_source_word", script.get("word", "unknown"))
    filename = f"ep{ep_num:03d}_{word}.mp4"
    local_path = videos_dir / filename
    
    print(f"  → 下载视频: {filename}")
    
    # 注意：下载万相视频时不要带 Authorization header
    response = requests.get(video_url, stream=True, timeout=120)
    response.raise_for_status()
    
    with open(local_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)
    
    file_size = local_path.stat().st_size / (1024 * 1024)
    print(f"  ✓ 下载完成: {local_path} ({file_size:.1f} MB)")
    
    # 保存视频元数据
    meta = {
        "video_file": str(local_path),
        "source_url": video_url,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "script": script,
    }
    meta_path = videos_dir / f"ep{ep_num:03d}_{word}_meta.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    
    return str(local_path)


def generate_video_async(script, config):
    """
    异步生成视频（提交任务后立即返回task_id，不等待）
    适合批量提交后统一轮询
    
    Args:
        script: 脚本 dict
        config: 全局配置
    
    Returns:
        str: task_id，失败返回 None
    """
    api_key = setup_api(config)
    video_config = config["video_defaults"]
    model = config["video_model"]

    # 使用标准 DashScope 端点
    base_url = "https://dashscope.aliyuncs.com/api/v1"
    
    url = f"{base_url}/services/aigc/video-generation/video-synthesis"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "X-DashScope-Async": "enable",
    }
    payload = {
        "model": model,
        "input": {
            "prompt": script["video_prompt"],
            "negative_prompt": script.get("negative_prompt", ""),
        },
        "parameters": {
            "resolution": video_config["resolution"],
            "ratio": video_config["ratio"],
            "duration": video_config["duration"],
            "prompt_extend": video_config.get("prompt_extend", True),
            "watermark": video_config.get("watermark", False),
        },
    }
    
    resp = requests.post(url, json=payload, headers=headers, timeout=30)
    data = resp.json()
    
    if "output" in data and "task_id" in data["output"]:
        task_id = data["output"]["task_id"]
        word = script.get("_source_word", script.get("word", "unknown"))
        print(f"  → 任务已提交: [{word}] task_id={task_id}")
        return task_id
    else:
        print(f"  ✗ 任务提交失败: {data}")
        return None


def poll_task(task_id, config, poll_interval=10, max_wait=600):
    """
    轮询任务状态直到完成
    
    Args:
        task_id: 任务ID
        config: 全局配置
        poll_interval: 轮询间隔（秒）
        max_wait: 最大等待时间（秒）
    
    Returns:
        str: 视频URL，失败返回 None
    """
    api_key = config["dashscope_api_key"]
    # 使用标准 DashScope 端点
    base_url = "https://dashscope.aliyuncs.com/api/v1"
    
    url = f"{base_url}/tasks/{task_id}"
    headers = {"Authorization": f"Bearer {api_key}"}
    
    start_time = time.time()
    while time.time() - start_time < max_wait:
        resp = requests.get(url, headers=headers, timeout=30)
        data = resp.json()
        
        status = data.get("output", {}).get("task_status", "UNKNOWN")
        
        if status == "SUCCEEDED":
            video_url = data["output"].get("video_url")
            print(f"  ✓ 任务完成: {task_id}")
            return video_url
        elif status == "FAILED":
            reason = data.get("output", {}).get("message", "unknown error")
            print(f"  ✗ 任务失败: {task_id} - {reason}")
            return None
        else:
            elapsed = int(time.time() - start_time)
            print(f"  ⏳ 等待中... ({elapsed}s, 状态: {status})")
            time.sleep(poll_interval)
    
    print(f"  ✗ 任务超时: {task_id}")
    return None


def batch_generate_videos(scripts, config):
    """
    批量生成视频（同步模式，逐个生成）
    
    Args:
        scripts: 脚本列表
        config: 全局配置
    
    Returns:
        list[dict]: 生成结果列表
    """
    results = []
    daily_limit = config.get("daily_video_limit", 5)
    
    for i, script in enumerate(scripts):
        if i >= daily_limit:
            print(f"\n⚠ 已达每日上限 ({daily_limit})，停止生成")
            break
        
        print(f"\n--- 视频 {i+1}/{min(len(scripts), daily_limit)} ---")
        video_path = generate_video(script, config)
        
        results.append({
            "script": script,
            "video_path": video_path,
            "success": video_path is not None,
        })
        
        # 生成间隔，避免API限流
        if i < len(scripts) - 1:
            print("  ⏳ 等待5秒后生成下一个...")
            time.sleep(5)
    
    return results


def prepare_publish_queue(results, config):
    """
    将成功生成的视频整理到发布队列
    
    Args:
        results: batch_generate_videos 的返回结果
        config: 全局配置
    
    Returns:
        list[dict]: 待发布内容列表
    """
    publish_dir = Path(config["paths"]["publish_queue"])
    publish_dir.mkdir(parents=True, exist_ok=True)
    
    queue = []
    for r in results:
        if not r["success"]:
            continue
        
        script = r["script"]
        publish_item = {
            "video_file": r["video_path"],
            "title": script.get("title", ""),
            "description": script.get("description", ""),
            "tags": script.get("tags", []),
            "word": script.get("_source_word", script.get("word", "")),
            "episode_number": script.get("episode_number", 0),
            "platforms": config.get("platforms", []),
        }
        queue.append(publish_item)
    
    # 保存发布队列
    queue_file = publish_dir / f"publish_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(queue_file, "w", encoding="utf-8") as f:
        json.dump(queue, f, ensure_ascii=False, indent=2)
    
    print(f"\n✓ 发布队列已保存: {queue_file} ({len(queue)} 条待发布)")
    return queue


if __name__ == "__main__":
    from script_writer import get_pending_scripts
    
    config = load_config()
    pending = get_pending_scripts(config["paths"]["scripts_dir"])
    
    if not pending:
        print("没有待生成的视频脚本。请先运行 script_writer.py 生成脚本。")
        sys.exit(0)
    
    print(f"=== 视频生成模块启动 ===")
    print(f"待生成: {len(pending)} 个视频\n")
    
    results = batch_generate_videos(pending, config)
    success_count = sum(1 for r in results if r["success"])
    
    print(f"\n=== 完成: {success_count}/{len(results)} 个视频生成成功 ===")
    
    if success_count > 0:
        queue = prepare_publish_queue(results, config)
