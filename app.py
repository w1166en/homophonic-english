"""H5应用 - 拍照→卡通→选词→生成专属谐音英语视频（完整管线）"""
import json, os, sys, time, uuid, base64, subprocess, re
import requests
from pathlib import Path
from flask import Flask, request, jsonify, send_from_directory

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    CONFIG = json.load(f)

UPLOAD_DIR = BASE_DIR / "uploads"
CARTOON_DIR = BASE_DIR / "cartoons"
VIDEOS_DIR = BASE_DIR / "videos"
WORDS_BANK_PATH = BASE_DIR / CONFIG["paths"]["words_bank"]
PROMPTS_DIR = BASE_DIR / CONFIG["paths"]["prompts_dir"]

for d in [UPLOAD_DIR, CARTOON_DIR, VIDEOS_DIR]:
    d.mkdir(exist_ok=True)


# ════════════════════════════════════════════
#  路由
# ════════════════════════════════════════════

@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/words")
def get_words():
    """返回单词库（按分类分组）"""
    with open(WORDS_BANK_PATH, "r", encoding="utf-8") as f:
        words = json.load(f)
    categories = {}
    for w in words:
        cat = w.get("category", "其他")
        categories.setdefault(cat, []).append({
            "word": w["word"],
            "phonetic": w.get("phonetic", ""),
            "meaning": w.get("meaning", ""),
            "homophone": w.get("homophone", ""),
        })
    return jsonify({"categories": categories})


@app.route("/cartoon", methods=["POST"])
def cartoon():
    """上传照片 → DashScope 卡通化 → 返回 base64 + OSS url"""
    if "photo" not in request.files:
        return jsonify({"error": "没有收到照片"}), 400

    photo = request.files["photo"]
    ds_key_override = request.form.get("cartoon_key", "").strip() or None
    ds_base_override = request.form.get("cartoon_url", "").strip() or None
    model_override = request.form.get("cartoon_model", "").strip() or None
    ext = Path(photo.filename).suffix.lower() if photo.filename else ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"

    uid = uuid.uuid4().hex[:12]
    filename = f"{uid}{ext}"
    filepath = UPLOAD_DIR / filename
    photo.save(str(filepath))
    size_kb = filepath.stat().st_size / 1024
    print(f"[卡通化] 收到照片: {filename} ({size_kb:.0f}KB)")

    try:
        # 1) 上传到 DashScope OSS
        img_url = upload_to_oss(str(filepath), ds_key_override, ds_base_override)
        if not img_url:
            return jsonify({"error": "图片上传OSS失败"}), 500

        # 2) 调用卡通化
        cartoon_result = cartoonize(img_url, ds_key_override, ds_base_override, model_override)
        if not cartoon_result:
            return jsonify({"error": "卡通化失败，请稍后重试"}), 500

        # cartoon_result 可能是 URL 字符串或 base64 字符串
        if cartoon_result.startswith("http"):
            cartoon_url = cartoon_result
            # 下载转 base64 给前端预览
            resp = requests.get(cartoon_url, timeout=30)
            b64 = base64.b64encode(resp.content).decode()
            cartoon_b64 = f"data:image/jpeg;base64,{b64}"
        else:
            cartoon_b64 = cartoon_result
            cartoon_url = ""

        # 保存原始照片 URL 供后续 i2v 使用
        meta = {"original_url": img_url, "cartoon_url": cartoon_url, "uid": uid}
        with open(CARTOON_DIR / f"{uid}.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)

        return jsonify({"success": True, "cartoon_b64": cartoon_b64, "cartoon_url": cartoon_url, "uid": uid})

    except Exception as e:
        print(f"[卡通化错误] {e}")
        return jsonify({"error": str(e)}), 500
    finally:
        if filepath.exists():
            filepath.unlink()


@app.route("/generate", methods=["POST"])
def generate():
    """选词 + 卡通图 → DeepSeek脚本 → 两段Agnes i2v → FFmpeg拼接 → 10秒视频"""
    data = request.json or {}
    word_str = data.get("word", "").strip()
    uid = data.get("uid", "").strip()

    # 用户可选 API 配置覆盖
    script_url = data.get("script_url", "").strip() or None
    script_key = data.get("script_key", "").strip() or None
    script_model = data.get("script_model", "").strip() or None
    video_url = data.get("video_url", "").strip() or None
    video_key = data.get("video_key", "").strip() or None
    video_model = data.get("video_model", "").strip() or None

    if not word_str:
        return jsonify({"error": "请选择一个单词"}), 400
    if not uid:
        return jsonify({"error": "请先上传照片并卡通化"}), 400

    # 查找单词
    with open(WORDS_BANK_PATH, "r", encoding="utf-8") as f:
        words = json.load(f)
    word_entry = next((w for w in words if w["word"].lower() == word_str.lower()), None)
    if not word_entry:
        return jsonify({"error": f"单词 '{word_str}' 不在词库中"}), 400

    # 读取卡通图信息
    meta_path = CARTOON_DIR / f"{uid}.json"
    if not meta_path.exists():
        return jsonify({"error": "卡通图不存在，请重新上传"}), 400
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    # 优先用 cartoon_url，没有就用 original_url
    img_url = meta.get("cartoon_url") or meta.get("original_url")
    if not img_url:
        return jsonify({"error": "卡通图URL丢失，请重新上传"}), 400

    word = word_entry["word"]
    meaning = word_entry.get("meaning", "")
    homophone = word_entry.get("homophone", "")

    print(f"\n{'='*50}")
    print(f"[生成] {word}({meaning}) 谐音:{homophone}")
    print(f"{'='*50}")

    try:
        # ── Step 1: DeepSeek 生成脚本 ──
        print("[Step 1] DeepSeek 生成脚本...")
        script = generate_script(word_entry, script_key, script_url, script_model)
        if not script:
            return jsonify({"error": "脚本生成失败，请重试"}), 500

        prompt1 = script.get("video_prompt_part1", "")
        prompt2 = script.get("video_prompt_part2", "")
        if not prompt1 or not prompt2:
            return jsonify({"error": "脚本缺少视频提示词"}), 500
        print(f"  Part1: {prompt1[:60]}...")
        print(f"  Part2: {prompt2[:60]}...")

        # ── Step 2: 第一段 i2v ──
        print("[Step 2] Agnes AI 图生视频 Part1...")
        task1 = submit_i2v_task(img_url, prompt1, video_key, video_url, video_model)
        if not task1:
            return jsonify({"error": "视频Part1提交失败"}), 500
        print(f"  task1={task1}")
        clip1_url = poll_agnes_task(task1, video_key, video_url)
        if not clip1_url:
            return jsonify({"error": "视频Part1生成失败"}), 500

        safe_word = re.sub(r"[^\w]", "_", word)
        ep = uuid.uuid4().hex[:6]
        clip1_path = VIDEOS_DIR / f"h5_{safe_word}_{ep}_p1.mp4"
        download_file(clip1_url, str(clip1_path))
        print(f"  Part1 下载: {clip1_path.name} ({clip1_path.stat().st_size/1024/1024:.1f}MB)")

        # ── Step 3: 第二段 i2v ──
        print("[Step 3] Agnes AI 图生视频 Part2...")
        task2 = submit_i2v_task(img_url, prompt2, video_key, video_url, video_model)
        if not task2:
            return jsonify({"error": "视频Part2提交失败"}), 500
        print(f"  task2={task2}")
        clip2_url = poll_agnes_task(task2, video_key, video_url)
        if not clip2_url:
            return jsonify({"error": "视频Part2生成失败"}), 500

        clip2_path = VIDEOS_DIR / f"h5_{safe_word}_{ep}_p2.mp4"
        download_file(clip2_url, str(clip2_path))
        print(f"  Part2 下载: {clip2_path.name} ({clip2_path.stat().st_size/1024/1024:.1f}MB)")

        # ── Step 4: FFmpeg 拼接 ──
        print("[Step 4] FFmpeg 拼接...")
        output_path = VIDEOS_DIR / f"h5_{safe_word}_{ep}.mp4"
        ok = concat_videos(str(clip1_path), str(clip2_path), str(output_path))
        if not ok:
            return jsonify({"error": "视频拼接失败"}), 500

        final_name = output_path.name
        final_size = output_path.stat().st_size / 1024 / 1024
        print(f"[完成] {final_name} ({final_size:.1f}MB)")

        # 清理分段
        for p in [clip1_path, clip2_path]:
            if p.exists():
                p.unlink()

        return jsonify({
            "success": True,
            "video_url": f"/video/{final_name}",
            "word": word,
            "meaning": meaning,
            "homophone": homophone,
            "title": script.get("title", ""),
        })

    except Exception as e:
        print(f"[生成错误] {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"生成失败: {str(e)}"}), 500


@app.route("/video/<filename>")
def serve_video(filename):
    return send_from_directory(str(VIDEOS_DIR), filename)


# ════════════════════════════════════════════
#  辅助函数
# ════════════════════════════════════════════

def upload_to_oss(filepath, ds_key_override=None, ds_base_override=None):
    """上传图片到 DashScope OSS，返回公网URL"""
    ds_key = ds_key_override or CONFIG["dashscope_api_key"]
    ds_base = ds_base_override or "https://dashscope.aliyuncs.com"
    headers = {"Authorization": f"Bearer {ds_key}"}

    with open(filepath, "rb") as f:
        resp = requests.post(
            f"{ds_base}/api/v1/files",
            headers=headers,
            files={"file": ("photo.jpg", f, "image/jpeg")},
            data={"purpose": "file-extract"},
            timeout=30,
        )
    data = resp.json()
    uploads = data.get("data", {}).get("uploaded_files", [])
    if not uploads:
        print(f"  OSS上传失败: {json.dumps(data, ensure_ascii=False)[:200]}")
        return None

    file_id = uploads[0]["file_id"]
    resp = requests.get(
        f"{ds_base}/api/v1/files/{file_id}",
        headers=headers,
        timeout=10,
    )
    url = resp.json().get("data", {}).get("url")
    print(f"  OSS: {file_id} -> {url[:60] if url else 'None'}...")
    return url


def cartoonize(img_url, ds_key_override=None, ds_base_override=None, model_override=None):
    """DashScope 卡通化"""
    ds_key = ds_key_override or CONFIG["dashscope_api_key"]
    ds_base = ds_base_override or "https://dashscope.aliyuncs.com"
    model = model_override or "wanx2.1-imageedit"
    headers = {
        "Authorization": f"Bearer {ds_key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    payload = {
        "model": model,
        "input": {
            "image_url": img_url,
        },
        "parameters": {
            "function": "control_cartoon_feature",
        },
    }

    print("  提交卡通化任务...")
    resp = requests.post(
        f"{ds_base}/api/v1/services/aigc/image2image/image-synthesis",
        json=payload,
        headers=headers,
        timeout=30,
    )
    data = resp.json()
    task_id = data.get("output", {}).get("task_id")
    if not task_id:
        print(f"  卡通化提交失败: {json.dumps(data, ensure_ascii=False)[:200]}")
        return None

    # 轮询等待结果
    print(f"  卡通化任务: {task_id}")
    poll_url = f"{ds_base}/api/v1/tasks/{task_id}"
    poll_headers = {"Authorization": f"Bearer {ds_key}"}

    for i in range(60):  # 最多等2分钟
        time.sleep(2)
        r = requests.get(poll_url, headers=poll_headers, timeout=15)
        d = r.json()
        status = d.get("output", {}).get("task_status", "")

        if status == "SUCCEEDED":
            results = d.get("output", {}).get("results", [])
            if results:
                result_url = results[0].get("url") or results[0].get("b64_image", "")
                print(f"  卡通化成功: {result_url[:60] if result_url else 'base64'}...")
                return result_url
            print(f"  卡通化成功但无结果: {json.dumps(d, ensure_ascii=False)[:200]}")
            return None
        elif status == "FAILED":
            print(f"  卡通化失败: {json.dumps(d, ensure_ascii=False)[:200]}")
            return None
        else:
            if i % 5 == 0:
                print(f"  等待卡通化... ({i*2}s, {status})")

    print("  卡通化超时")
    return None


def generate_script(word_entry, key_override=None, base_override=None, model_override=None):
    """DeepSeek 生成视频脚本"""
    api_key = key_override or CONFIG["script_api_key"]
    api_base = base_override or CONFIG["script_api_base"]
    model = model_override or CONFIG.get("script_model", "deepseek-chat")

    # 加载 prompt 模板
    prompt_file = PROMPTS_DIR / "script_writer_prompt.md"
    system_prompt = ""
    if prompt_file.exists():
        with open(prompt_file, "r", encoding="utf-8") as f:
            system_prompt = f.read()

    word = word_entry["word"]
    meaning = word_entry.get("meaning", "")
    homophone = word_entry.get("homophone", "")
    phonetic = word_entry.get("phonetic", "")

    user_msg = (
        f"请根据以下单词生成一个谐音英语教学短视频脚本，仅输出JSON对象：\n"
        f"单词: {word}\n"
        f"音标: {phonetic}\n"
        f"中文含义: {meaning}\n"
        f"中文谐音: {homophone}\n"
        f"集数: 0"
    )

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.8,
        "max_tokens": 2000,
    }

    for attempt in range(3):
        try:
            resp = requests.post(
                f"{api_base}/chat/completions",
                json=payload,
                headers=headers,
                timeout=60,
            )
            data = resp.json()
            content = data["choices"][0]["message"]["content"]

            # 清理可能的 Markdown 包裹
            content = content.strip()
            if content.startswith("```"):
                content = re.sub(r"^```\w*\n?", "", content)
                content = re.sub(r"\n?```$", "", content)

            script = json.loads(content)
            print(f"  脚本生成成功 (尝试{attempt+1}): {script.get('title', '')}")
            return script

        except json.JSONDecodeError as e:
            print(f"  JSON解析失败 (尝试{attempt+1}): {e}")
            time.sleep(1)
        except Exception as e:
            print(f"  脚本生成异常 (尝试{attempt+1}): {e}")
            time.sleep(2)

    return None


def submit_i2v_task(img_url, prompt, key_override=None, base_override=None, model_override=None):
    """提交 Agnes AI 图生视频任务"""
    agnes_key = key_override or CONFIG["agnes_api_key"]
    agnes_base = base_override or CONFIG["agnes_api_base"]
    model = model_override or CONFIG.get("agnes_video_model", "agnes-video-v2.0")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {agnes_key}",
    }
    payload = {
        "model": model,
        "prompt": prompt,
        "image": img_url,
        "seconds": "5",
        "size": "832x1472",
    }

    resp = requests.post(
        f"{agnes_base}/v1/videos", json=payload, headers=headers, timeout=60
    )
    data = resp.json()
    if "error" in data:
        print(f"  i2v提交失败: {data['error']}")
        return None
    return data.get("task_id") or data.get("id")


def poll_agnes_task(task_id, key_override=None, base_override=None, max_wait=300):
    """轮询 Agnes AI 任务状态"""
    agnes_key = key_override or CONFIG["agnes_api_key"]
    agnes_base = base_override or CONFIG["agnes_api_base"]
    url = f"{agnes_base}/v1/videos/{task_id}"
    headers = {"Authorization": f"Bearer {agnes_key}"}

    start = time.time()
    while time.time() - start < max_wait:
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            data = resp.json()
            status = data.get("status", "unknown")
            progress = data.get("progress", 0)

            elapsed = int(time.time() - start)
            if elapsed % 30 < 12:
                print(f"  等待中... ({elapsed}s, {progress}%, {status})")

            if status == "completed":
                video_url = data.get("metadata", {}).get("url")
                print(f"  完成: {video_url[:60] if video_url else 'None'}...")
                return video_url
            elif status == "failed":
                print(f"  任务失败: {json.dumps(data, ensure_ascii=False)[:200]}")
                return None
        except Exception as e:
            print(f"  轮询异常: {e}")

        time.sleep(10)

    print("  轮询超时")
    return None


def download_file(url, filepath):
    """下载文件"""
    resp = requests.get(url, timeout=120, stream=True)
    with open(filepath, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)
    return Path(filepath).stat().st_size > 0


def concat_videos(clip1, clip2, output):
    """FFmpeg 拼接两段视频"""
    list_file = os.path.join(os.path.dirname(output), "_concat_list.txt")
    abs1 = os.path.abspath(clip1).replace("\\", "/")
    abs2 = os.path.abspath(clip2).replace("\\", "/")

    with open(list_file, "w", encoding="utf-8") as f:
        f.write(f"file '{abs1}'\nfile '{abs2}'\n")

    try:
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", list_file, "-c", "copy", output,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            print(f"  FFmpeg错误: {result.stderr[:200]}")
            return False
        return Path(output).stat().st_size > 0
    finally:
        if os.path.exists(list_file):
            os.remove(list_file)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    print("=== 谐音英语 H5 应用 (完整管线版) ===")
    print(f"词库: {WORDS_BANK_PATH.name}")
    print(f"本机: http://localhost:{port}")
    print()
    app.run(host="0.0.0.0", port=port, debug=False)
