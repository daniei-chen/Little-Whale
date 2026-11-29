"use strict";
const $ = (id) => document.getElementById(id);
let current = null;
let expiryTimer;
let batchController;
let parseController;
let resultText = "";
let imageIndex = 0;
let expired = false;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
function detectPlatform() {
  const text = $("share-text").value;
  const hosts = [...text.matchAll(/https?:\/\/[^\s<>"，。]+/gi)].flatMap(match => {
    try { return [new URL(match[0]).hostname.toLowerCase()]; } catch { return []; }
  });
  const has = domain => hosts.some(host => host === domain || host.endsWith(`.${domain}`));
  const douyin = has("douyin.com") || has("iesdouyin.com");
  const xhs = has("xiaohongshu.com") || has("xhslink.com");
  $("detected-label").textContent = douyin && xhs ? "请一次保留一个作品链接" : douyin ? "已识别 · 抖音" : xhs ? "已识别 · 小红书" : "自动识别平台";
  $("detected-platform").classList.toggle("detected", douyin || xhs);
  $("clear-input").hidden = !text;
}
function showImage(index) {
  if (!current || expired) return;
  imageIndex = (index + current.assets.length) % current.assets.length;
  const asset = current.assets[imageIndex];
  $("large-image").src = asset.preview_url;
  $("large-image").alt = `作品图片 ${imageIndex + 1}`;
  $("download-large").href = asset.download_url;
  $("image-dialog-title").textContent = `图片预览 · ${imageIndex + 1} / ${current.assets.length}`;
  $("image-prev").hidden = $("image-next").hidden = current.assets.length < 2;
  if (!$("image-dialog").open) $("image-dialog").showModal();
}
function setBusy(busy) {
  $("parse-form").setAttribute("aria-busy", String(busy));
  $("submit").disabled = busy;
  $("share-text").readOnly = busy;
  $("paste").disabled = busy;
  $("clear-input").disabled = busy;
  $("reparse").disabled = busy;
  $("spinner").hidden = !busy;
  $("submit-icon").hidden = busy;
  $("progress").hidden = !busy;
  $("submit-label").textContent = busy ? "正在解析" : "开始解析";
}
function notice(message = "", error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
  $("notice").hidden = !message;
}
function resetResult() {
  batchController?.abort();
  clearTimeout(expiryTimer);
  current = null;
  expired = false;
  $("video").pause();
  $("video").removeAttribute("src");
  $("video").removeAttribute("poster");
  $("video").load();
  $("gallery").replaceChildren();
  $("large-image").removeAttribute("src");
  $("image-dialog").close();
  $("results").hidden = true;
  $("empty-state").hidden = false;
}
function selectedImages() {
  if (!current) return [];
  return [...$("gallery").querySelectorAll("input:checked")].map(input => current.assets[Number(input.value)]);
}
function updateSelection() {
  if (!current) return;
  const count = selectedImages().length;
  $("select-all").checked = count === current.assets.length;
  $("select-all").indeterminate = count > 0 && count < current.assets.length;
  $("download-selected").disabled = count === 0 || expired;
  $("download-selected").textContent = `下载选中 ${count} 张`;
  for (const input of $("gallery").querySelectorAll("input")) input.closest(".image-card").classList.toggle("unselected", !input.checked);
}
function render(data) {
  current = data;
  $("result-platform").textContent = data.platform === "douyin" ? "抖音 · 解析结果" : "小红书 · 解析结果";
  $("result-title").textContent = data.title;
  $("result-author").textContent = data.author ? `作者：${data.author}` : "";
  $("warnings").replaceChildren(...data.warnings.map(value => { const p = document.createElement("p"); p.textContent = value; return p; }));
  $("warnings").hidden = !data.warnings.length;
  const isVideo = data.assets[0]?.kind === "video";
  $("result-kind").textContent = isVideo ? "视频作品" : `图集 · ${data.assets.length} 张`;
  $("video-result").hidden = !isVideo;
  $("gallery-result").hidden = isVideo;
  if (isVideo) {
    if (data.cover_url) $("video").poster = data.cover_url;
    $("video").src = data.assets[0].preview_url;
    $("download-video").href = data.assets[0].download_url;
    $("video-help").textContent = "若浏览器不支持此视频编码，可直接下载后播放。";
  } else {
    for (const [index, asset] of data.assets.entries()) {
      const card = document.createElement("article");
      card.className = "image-card";
      const open = document.createElement("button");
      open.type = "button"; open.className = "image-open"; open.setAttribute("aria-label", `放大第 ${index + 1} 张图片`);
      const image = document.createElement("img");
      image.loading = "lazy"; image.alt = `作品图片 ${index + 1}`; image.src = asset.preview_url;
      image.addEventListener("error", () => { const p = document.createElement("p"); p.className = "image-failed"; p.textContent = "图片加载失败，可重新解析后重试"; card.append(p); }, { once: true });
      open.append(image);
      open.addEventListener("click", () => showImage(index));
      const bar = document.createElement("div"); bar.className = "image-bar";
      const label = document.createElement("label"); label.className = "image-select";
      const input = document.createElement("input"); input.type = "checkbox"; input.checked = true; input.value = index;
      input.setAttribute("aria-label", `选择第 ${index + 1} 张图片`); input.addEventListener("change", updateSelection);
      label.append(input, String(index + 1).padStart(2, "0"));
      const download = document.createElement("a"); download.href = asset.download_url; download.textContent = "下载";
      download.download = ""; download.setAttribute("aria-label", `下载第 ${index + 1} 张图片`);
      bar.append(label, download); card.append(open, bar); $("gallery").append(card);
    }
    $("image-count").textContent = `（共 ${data.assets.length} 张）`;
    updateSelection();
  }
  const minutes = Math.round(data.expires_in / 60);
  $("expiry").textContent = `结果约 ${minutes} 分钟内有效，过期后重新解析即可。图片和视频不会保存在服务器磁盘上。`;
  expiryTimer = setTimeout(() => {
    expired = true; batchController?.abort(); $("image-dialog").close();
    $("expiry").textContent = "本次结果已过期，请点击「重新解析」获取新的预览与下载地址。";
    if (!isVideo) updateSelection();
  }, data.expires_in * 1000);
  $("results").hidden = false;
  $("empty-state").hidden = true;
  $("results").focus({ preventScroll: true });
  $("results").scrollIntoView({ behavior: reducedMotion.matches ? "instant" : "smooth", block: "start" });
}
$("parse-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (parseController) return;
  const text = $("share-text").value.trim();
  if (!text) { notice("请先粘贴一条分享链接。", true); $("share-text").focus(); return; }
  resetResult(); notice();
  setBusy(true);
  const controller = new AbortController(); parseController = controller;
  let timedOut = false, seconds = 0;
  $("progress-copy").textContent = "正在读取作品信息……";
  const clock = setInterval(() => {
    seconds += 1;
    $("progress-copy").textContent = seconds < 8 ? `正在读取作品信息 · ${seconds} 秒` : `正在尝试可用的解析方式，请稍候 · ${seconds} 秒`;
  }, 1000);
  const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 75000);
  try {
    const response = await fetch("/api/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }), signal: controller.signal });
    const data = await response.json().catch(() => { throw new Error("服务器返回了异常响应，请稍后重试。"); });
    if (!response.ok) throw new Error(data.error || "解析失败，请稍后重试。");
    resultText = text;
    render(data);
  } catch (error) {
    if (controller.signal.aborted) notice(timedOut ? "解析等待超时，请稍后重试。" : "已取消等待。可以调整链接后重新解析。", timedOut);
    else notice(error instanceof TypeError ? "连接中断，请检查网络后重试。" : error.message, true);
  } finally {
    clearInterval(clock); clearTimeout(timeout); parseController = null; setBusy(false);
  }
});
$("paste").addEventListener("click", async () => {
  try { $("share-text").value = (await navigator.clipboard.readText()).slice(0, 8192); detectPlatform(); $("share-text").focus(); notice(); }
  catch { notice("浏览器没有授予剪贴板权限，请长按输入框或按 Ctrl / Cmd + V 粘贴。"); $("share-text").focus(); }
});
$("clear").addEventListener("click", () => { resetResult(); notice(); $("share-text").focus(); });
$("select-all").addEventListener("change", () => { for (const input of $("gallery").querySelectorAll("input")) input.checked = $("select-all").checked; updateSelection(); });
$("download-selected").addEventListener("click", async () => {
  if (expired) return;
  const assets = selectedImages();
  batchController?.abort(); batchController = new AbortController(); const signal = batchController.signal;
  $("download-selected").disabled = true;
  notice(`准备下载 ${assets.length} 张图片；如浏览器询问，请允许下载多个文件。`);
  try {
    for (const [index, asset] of assets.entries()) {
      if (signal.aborted) break;
      $("download-selected").textContent = `发送下载请求 ${index + 1} / ${assets.length}`;
      const link = document.createElement("a"); link.href = asset.download_url; link.download = ""; document.body.append(link); link.click(); link.remove();
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    if (!signal.aborted) notice("已向浏览器发出下载请求。若有图片未保存，可使用图片下方的单独下载按钮。");
  } finally { if (!signal.aborted) updateSelection(); }
});
$("video").addEventListener("error", () => { if (current) $("video-help").textContent = "浏览器未能播放此资源，可能是编码不受支持或地址已过期。可先尝试下载，或重新解析。"; });
$("image-dialog").addEventListener("close", () => $("large-image").removeAttribute("src"));
$("share-text").addEventListener("input", detectPlatform);
$("share-text").addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault(); if (!parseController) $("parse-form").requestSubmit();
  }
});
if (/Mac|iPhone|iPad/.test(navigator.platform)) $("modifier-key").textContent = "⌘";
$("clear-input").addEventListener("click", () => { $("share-text").value = ""; detectPlatform(); notice(); $("share-text").focus(); });
$("cancel-parse").addEventListener("click", () => parseController?.abort());
$("reparse").addEventListener("click", () => { $("share-text").value = resultText; detectPlatform(); $("parse-form").requestSubmit(); });
$("close-dialog").addEventListener("click", () => $("image-dialog").close());
$("image-prev").addEventListener("click", () => showImage(imageIndex - 1));
$("image-next").addEventListener("click", () => showImage(imageIndex + 1));
$("image-dialog").addEventListener("keydown", event => {
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault(); showImage(imageIndex + (event.key === "ArrowRight" ? 1 : -1));
  }
});
$("results").addEventListener("click", event => {
  if (expired && event.target.closest('a[href^="/api/media/"]')) {
    event.preventDefault(); notice("下载地址已过期，请在结果下方点击「重新解析」。", true);
  }
});
fetch("/healthz", { signal: AbortSignal.timeout(8000) }).then(response => {
  if (!response.ok) throw new Error("unhealthy");
  $("service-status").textContent = "服务已就绪";
  $("service-status").classList.add("online");
}).catch(() => {
  $("service-status").textContent = "服务连接待检查";
  $("service-status").classList.add("offline");
});
