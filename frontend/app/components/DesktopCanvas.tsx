"use client";

import { useEffect, useRef, type RefObject } from "react";

// Present decoded pixels through a 2D backing store. Embedded browsers can
// composite a black native video layer even when decoded frames are available.
export function DesktopCanvas({
  video,
  fill = false,
}: {
  video: RefObject<HTMLVideoElement | null>;
  fill?: boolean;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const player = video.current;
    const canvas = ref.current;
    if (!player || !canvas) return;
    let callback: number | undefined;
    let timer: ReturnType<typeof setInterval> | undefined;
    function paint() {
      if (!player || !canvas || !player.videoWidth || player.readyState < 2) return;
      if (canvas.width !== player.videoWidth || canvas.height !== player.videoHeight) {
        canvas.width = player.videoWidth;
        canvas.height = player.videoHeight;
      }
      const context = canvas.getContext("2d", { willReadFrequently: true });
      if (!context) return;
      context.drawImage(player, 0, 0);
      // Keep the media clock and audio, but remove the native video surface.
      if (player.style.opacity !== "0") player.style.opacity = "0";
    }
    function frame() {
      paint();
      callback = player!.requestVideoFrameCallback(frame);
    }
    // Seek and timeupdate also cover paused seeks and throttled frame callbacks.
    const events = ["loadeddata", "playing", "seeked", "timeupdate"];
    events.forEach((event) => player.addEventListener(event, paint));
    paint();
    if (player.requestVideoFrameCallback) callback = player.requestVideoFrameCallback(frame);
    else
      timer = setInterval(() => {
        if (!player.paused) paint();
      }, 50);
    return () => {
      events.forEach((event) => player.removeEventListener(event, paint));
      if (callback !== undefined) player.cancelVideoFrameCallback(callback);
      clearInterval(timer);
      player.style.removeProperty("opacity");
    };
  }, [video]);

  return (
    <canvas
      ref={ref}
      aria-hidden="true"
      className={`pointer-events-none absolute inset-0 h-full w-full rounded ${fill ? "object-fill" : "object-contain"}`}
    />
  );
}
