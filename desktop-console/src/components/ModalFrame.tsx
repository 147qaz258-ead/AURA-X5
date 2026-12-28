import type { ReactNode } from "react";
import { createPortal } from "react-dom";

export function ModalFrame({
  children,
  onClose,
  className = "",
}: {
  children: ReactNode;
  onClose: () => void;
  className?: string;
}) {
  const modal = (
    <div className="overlay-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section className={`modal ${className}`} role="dialog" aria-modal="true">{children}</section>
    </div>
  );
  return typeof document !== "undefined" ? createPortal(modal, document.body) : modal;
}
