import {
  Download,
  ImageOff,
  LoaderCircle,
  RotateCcw,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type SyntheticEvent,
} from "react";
import { createPortal } from "react-dom";
import styles from "./AssetImageViewer.module.css";

const MIN_SCALE = 0.5;
const MAX_SCALE = 5;
const ZOOM_STEP = 1.25;
const DRAG_THRESHOLD_PX = 5;
const KNOWN_EXTENSIONS = new Set([
  "png",
  "jpg",
  "jpeg",
  "webp",
  "gif",
  "avif",
  "bmp",
  "svg",
]);

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not(:disabled)",
  "input:not(:disabled)",
  "select:not(:disabled)",
  "textarea:not(:disabled)",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

type LoadState = "loading" | "ready" | "failed";

type Transform = {
  scale: number;
  x: number;
  y: number;
};

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function getExtensionFromUrl(url: string): string {
  if (!url || url.startsWith("blob:") || url.startsWith("data:")) return "";
  try {
    const pathname = new URL(url, window.location.href).pathname;
    const match = pathname.match(/\.([a-z0-9]+)$/i);
    if (!match) return "";
    const ext = match[1].toLowerCase();
    return KNOWN_EXTENSIONS.has(ext) ? ext : "";
  } catch {
    const clean = url.split(/[?#]/)[0] ?? "";
    const match = clean.match(/\.([a-z0-9]+)$/i);
    if (!match) return "";
    const ext = match[1].toLowerCase();
    return KNOWN_EXTENSIONS.has(ext) ? ext : "";
  }
}

function buildDownloadName(label: string, url: string): string {
  const sanitized = label
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^\.+|\.+$/g, "")
    .slice(0, 80);

  const base = sanitized || "asset-image";
  const ext = getExtensionFromUrl(url);
  if (!ext) return base;
  if (new RegExp(`\\.${ext}$`, "i").test(base)) return base;
  return `${base}.${ext}`;
}

export function AssetImageViewer({
  url,
  label,
  onClose,
}: {
  url: string;
  label: string;
  onClose: () => void;
}) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const onCloseRef = useRef(onClose);
  const closingRef = useRef(false);

  const pointersRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  const dragOriginRef = useRef<{ x: number; y: number; startX: number; startY: number } | null>(null);
  const pinchRef = useRef<{ distance: number; scale: number } | null>(null);
  const movedRef = useRef(false);
  const startedOnBackdrop = useRef(false);

  const [loadState, setLoadState] = useState<LoadState>(url ? "loading" : "failed");
  const [dimensions, setDimensions] = useState<{ width: number; height: number } | null>(null);
  const [transform, setTransform] = useState<Transform>({ scale: 1, x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const requestClose = useCallback(() => {
    if (closingRef.current) return;
    closingRef.current = true;
    onCloseRef.current();
  }, []);

  const clampOffset = useCallback((nextScale: number, x: number, y: number) => {
    const viewport = viewportRef.current;
    if (!viewport || nextScale <= 1) {
      return { scale: nextScale, x: 0, y: 0 };
    }
    const maxX = Math.max(0, (viewport.clientWidth * (nextScale - 1)) / 2 + 64);
    const maxY = Math.max(0, (viewport.clientHeight * (nextScale - 1)) / 2 + 64);
    return {
      scale: nextScale,
      x: clamp(x, -maxX, maxX),
      y: clamp(y, -maxY, maxY),
    };
  }, []);

  const resetView = useCallback(() => {
    setTransform({ scale: 1, x: 0, y: 0 });
  }, []);

  const zoomTo = useCallback(
    (targetScale: number) => {
      setTransform((prev) => {
        const nextScale = clamp(Number(targetScale.toFixed(2)), MIN_SCALE, MAX_SCALE);
        if (nextScale <= 1) return { scale: nextScale, x: 0, y: 0 };
        const ratio = nextScale / prev.scale;
        return clampOffset(nextScale, prev.x * ratio, prev.y * ratio);
      });
    },
    [clampOffset],
  );

  const zoomIn = useCallback(() => {
    setTransform((prev) => {
      const nextScale = clamp(Number((prev.scale * ZOOM_STEP).toFixed(2)), MIN_SCALE, MAX_SCALE);
      const ratio = nextScale / prev.scale;
      return clampOffset(nextScale, prev.x * ratio, prev.y * ratio);
    });
  }, [clampOffset]);

  const zoomOut = useCallback(() => {
    setTransform((prev) => {
      const nextScale = clamp(Number((prev.scale / ZOOM_STEP).toFixed(2)), MIN_SCALE, MAX_SCALE);
      if (nextScale <= 1) return { scale: nextScale, x: 0, y: 0 };
      const ratio = nextScale / prev.scale;
      return clampOffset(nextScale, prev.x * ratio, prev.y * ratio);
    });
  }, [clampOffset]);

  // Reset media state whenever url changes
  useEffect(() => {
    setTransform({ scale: 1, x: 0, y: 0 });
    setDimensions(null);
    if (!url) {
      setLoadState("failed");
      return;
    }
    const img = imgRef.current;
    if (img && img.complete) {
      if (img.naturalWidth > 0) {
        setDimensions({ width: img.naturalWidth, height: img.naturalHeight });
        setLoadState("ready");
      } else {
        setLoadState("failed");
      }
      return;
    }
    setLoadState("loading");
  }, [url]);

  // Open native modal dialog, isolate Escape/Tab from outer document listeners, restore focus on close
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    closingRef.current = false;
    const opener = document.activeElement as HTMLElement | null;

    if (!dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }

    queueMicrotask(() => {
      closeButtonRef.current?.focus();
    });

    const getFocusables = () =>
      Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => !el.hidden && el.getAttribute("aria-hidden") !== "true",
      );

    const handleNativeKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation?.();
        requestClose();
        return;
      }

      if (event.key === "Tab") {
        event.stopPropagation();
        event.stopImmediatePropagation?.();
        const items = getFocusables();
        if (!items.length) {
          event.preventDefault();
          dialog.focus();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        const active = document.activeElement;
        if (event.shiftKey && (active === first || !dialog.contains(active))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && (active === last || !dialog.contains(active))) {
          event.preventDefault();
          first.focus();
        }
        return;
      }

      if (imgRef.current?.dataset.ready !== "true" || event.metaKey || event.ctrlKey) return;
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        event.stopPropagation();
        zoomIn();
      } else if (event.key === "-") {
        event.preventDefault();
        event.stopPropagation();
        zoomOut();
      } else if (event.key === "0") {
        event.preventDefault();
        event.stopPropagation();
        resetView();
      }
    };

    const handleCancel = (event: Event) => {
      event.preventDefault();
      event.stopPropagation();
      requestClose();
    };

    dialog.addEventListener("keydown", handleNativeKeyDown);
    dialog.addEventListener("cancel", handleCancel);

    return () => {
      dialog.removeEventListener("keydown", handleNativeKeyDown);
      dialog.removeEventListener("cancel", handleCancel);
      if (dialog.open) {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.removeAttribute("open");
      }
      queueMicrotask(() => {
        if (opener && opener.isConnected && typeof opener.focus === "function") {
          opener.focus();
        }
      });
    };
  }, [requestClose, resetView, zoomIn, zoomOut]);

  // Native non-passive wheel listener for smooth zoom
  useEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;

    const handleWheel = (event: WheelEvent) => {
      if (loadState !== "ready") return;
      event.preventDefault();
      const factor = event.deltaY < 0 ? 1.14 : 1 / 1.14;
      setTransform((prev) => {
        const nextScale = clamp(Number((prev.scale * factor).toFixed(2)), MIN_SCALE, MAX_SCALE);
        if (nextScale <= 1) return { scale: nextScale, x: 0, y: 0 };
        const ratio = nextScale / prev.scale;
        return clampOffset(nextScale, prev.x * ratio, prev.y * ratio);
      });
    };

    viewport.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      viewport.removeEventListener("wheel", handleWheel);
    };
  }, [clampOffset, loadState]);

  const handleImageLoad = (event: SyntheticEvent<HTMLImageElement>) => {
    const img = event.currentTarget;
    if (img.naturalWidth > 0) {
      setDimensions({ width: img.naturalWidth, height: img.naturalHeight });
    }
    setLoadState("ready");
  };

  const handleImageError = () => {
    setLoadState("failed");
  };

  const handlePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    if (event.target !== event.currentTarget && event.target !== imgRef.current) return;
    const viewport = viewportRef.current;
    if (!viewport) return;

    event.currentTarget.setPointerCapture?.(event.pointerId);
    pointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });

    if (pointersRef.current.size === 1) {
      startedOnBackdrop.current = event.target === event.currentTarget;
      movedRef.current = false;
      dragOriginRef.current = {
        x: transform.x,
        y: transform.y,
        startX: event.clientX,
        startY: event.clientY,
      };
      pinchRef.current = null;
      if (loadState === "ready" && transform.scale > 1) {
        setDragging(true);
      }
    } else if (pointersRef.current.size === 2 && loadState === "ready") {
      const [p1, p2] = Array.from(pointersRef.current.values());
      const distance = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      pinchRef.current = { distance, scale: transform.scale };
      dragOriginRef.current = null;
      movedRef.current = true;
      setDragging(false);
    }
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!pointersRef.current.has(event.pointerId)) return;
    pointersRef.current.set(event.pointerId, { x: event.clientX, y: event.clientY });

    if (pointersRef.current.size === 2 && pinchRef.current && loadState === "ready") {
      const [p1, p2] = Array.from(pointersRef.current.values());
      const distance = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      if (pinchRef.current.distance > 0) {
        const nextScale = clamp(
          Number(((distance / pinchRef.current.distance) * pinchRef.current.scale).toFixed(2)),
          MIN_SCALE,
          MAX_SCALE,
        );
        setTransform((prev) => clampOffset(nextScale, prev.x, prev.y));
      }
      return;
    }

    const origin = dragOriginRef.current;
    if (!origin) return;
    const dx = event.clientX - origin.startX;
    const dy = event.clientY - origin.startY;
    if (Math.hypot(dx, dy) > DRAG_THRESHOLD_PX) {
      movedRef.current = true;
    }
    if (loadState === "ready" && transform.scale > 1) {
      setTransform((prev) => clampOffset(prev.scale, origin.x + dx, origin.y + dy));
    }
  };

  const handlePointerEnd = (event: ReactPointerEvent<HTMLDivElement>) => {
    const hadPointer = pointersRef.current.has(event.pointerId);
    const wasBackgroundClick =
      hadPointer &&
      pointersRef.current.size === 1 &&
      startedOnBackdrop.current &&
      !movedRef.current &&
      event.target === event.currentTarget;

    pointersRef.current.delete(event.pointerId);
    if (pointersRef.current.size < 2) {
      pinchRef.current = null;
    }
    if (pointersRef.current.size === 0) {
      dragOriginRef.current = null;
      setDragging(false);
    }

    if (wasBackgroundClick && event.type === "pointerup") {
      requestClose();
    }
  };

  const handleDoubleClick = () => {
    if (loadState !== "ready") return;
    if (transform.scale > 1.05) {
      resetView();
    } else {
      zoomTo(2);
    }
  };

  const downloadName = useMemo(() => buildDownloadName(label, url), [label, url]);
  const displayLabel = label.trim() || "原图预览";
  const zoomPercent = Math.round(transform.scale * 100);
  const isReady = loadState === "ready";
  const isFit = Math.abs(transform.scale - 1) < 0.01 && transform.x === 0 && transform.y === 0;

  return createPortal(
    <dialog
      ref={dialogRef}
      className={styles.dialog}
      aria-labelledby={titleId}
      aria-modal="true"
      tabIndex={-1}
      onClick={(event) => {
        if (event.target === dialogRef.current) {
          requestClose();
        }
      }}
    >
      <div className={styles.shell}>
        <header className={styles.toolbar}>
          <div className={styles.meta}>
            <h2 id={titleId} className={styles.title} title={displayLabel}>
              {displayLabel}
            </h2>
            {dimensions && isReady ? (
              <span className={styles.dimensions}>
                {dimensions.width} × {dimensions.height}
              </span>
            ) : null}
          </div>

          <div className={styles.actions}>
            {url && loadState !== "failed" ? (
              <a
                className={styles.downloadLink}
                href={url}
                download={downloadName}
                rel="noopener"
              >
                <Download size={15} aria-hidden="true" />
                <span>下载原图</span>
              </a>
            ) : null}
            <button
              ref={closeButtonRef}
              type="button"
              className={styles.iconButton}
              aria-label="关闭原图预览"
              title="关闭 (Esc)"
              onClick={requestClose}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>
        </header>

        <div
          ref={viewportRef}
          className={styles.viewport}
          data-zoomed={transform.scale > 1 ? "true" : "false"}
          data-dragging={dragging ? "true" : "false"}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerEnd}
          onPointerCancel={handlePointerEnd}
          onDoubleClick={handleDoubleClick}
        >
          {url && loadState !== "failed" ? (
            <img
              ref={imgRef}
              src={url}
              alt={displayLabel}
              className={styles.image}
              data-ready={isReady ? "true" : "false"}
              draggable={false}
              decoding="async"
              style={{
                transform: `translate3d(${transform.x}px, ${transform.y}px, 0) scale(${transform.scale})`,
              }}
              onLoad={handleImageLoad}
              onError={handleImageError}
            />
          ) : null}

          {loadState === "loading" ? (
            <div className={styles.stateCard} role="status">
              <LoaderCircle size={22} className={styles.spinner} aria-hidden="true" />
              <span className={styles.stateTitle}>正在加载原图…</span>
            </div>
          ) : null}

          {loadState === "failed" ? (
            <div className={styles.stateCard} role="alert">
              <span className={styles.errorIcon} aria-hidden="true">
                <ImageOff size={22} />
              </span>
              <span className={styles.stateTitle}>原图加载失败</span>
              <span className={styles.stateHint}>
                图片可能已失效或无法访问，请关闭后重试。
              </span>
              <button
                type="button"
                className={styles.stateAction}
                onClick={requestClose}
              >
                关闭预览
              </button>
            </div>
          ) : null}
        </div>

        <footer className={styles.zoomDock} aria-label="缩放控制">
          <div className={styles.zoomCapsule}>
            <button
              type="button"
              className={styles.dockButton}
              aria-label="缩小"
              title="缩小 (-)"
              disabled={!isReady || transform.scale <= MIN_SCALE}
              onClick={zoomOut}
            >
              <ZoomOut size={16} aria-hidden="true" />
            </button>
            <span className={styles.zoomValue} aria-live="polite">
              {zoomPercent}%
            </span>
            <button
              type="button"
              className={styles.dockButton}
              aria-label="放大"
              title="放大 (+)"
              disabled={!isReady || transform.scale >= MAX_SCALE}
              onClick={zoomIn}
            >
              <ZoomIn size={16} aria-hidden="true" />
            </button>
            <span className={styles.dockDivider} aria-hidden="true" />
            <button
              type="button"
              className={styles.fitButton}
              aria-label="适应窗口"
              title="适应窗口 (0)"
              disabled={!isReady || isFit}
              onClick={resetView}
            >
              <RotateCcw size={14} aria-hidden="true" />
              <span>适应窗口</span>
            </button>
          </div>
        </footer>
      </div>
    </dialog>,
    document.body,
  );
}
