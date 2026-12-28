// Xvfb can draw only a mouse pointer on black while the desktop opens.
// Sample a small grid so the startup hint disappears as soon as content appears.
export function blankDesktop(video: HTMLVideoElement) {
  if (!video.videoWidth || video.readyState < 2) return false;
  const canvas = document.createElement("canvas");
  canvas.width = 32;
  canvas.height = 20;
  const ctx = canvas.getContext("2d");
  if (!ctx) return false;
  try {
    ctx.drawImage(video, 0, 0, 32, 20);
    const pixels = ctx.getImageData(0, 0, 32, 20).data;
    let lit = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (Math.max(pixels[i], pixels[i + 1], pixels[i + 2]) > 10 && ++lit > 3) return false;
    }
    return true;
  } catch {
    // An unreadable frame should never prevent playback.
    return false;
  }
}
