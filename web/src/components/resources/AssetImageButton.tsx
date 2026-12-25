import { ZoomIn } from "lucide-react";
import { useState, type ReactNode } from "react";
import { AssetImageViewer } from "./AssetImageViewer";
import styles from "./AssetImageButton.module.css";

export function AssetImageButton({ url, label, children, disabled }: {url: string; label: string; children: ReactNode; disabled?: boolean}) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" disabled={disabled} className={styles.trigger} aria-haspopup="dialog" aria-label={"放大预览 " + label}
      title="放大预览与下载" onClick={() => setOpen(true)}>
      {children}
      <span aria-hidden className={styles.zoom}><ZoomIn size={16} /></span>
    </button>
    {open && <AssetImageViewer key={url} url={url} label={label} onClose={() => setOpen(false)} />}
  </>;
}
