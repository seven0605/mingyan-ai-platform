import { useLayoutEffect, useRef, type ReactNode } from "react";

interface ModalProps {
  className: string;
  children: ReactNode;
  onDismiss: () => void;
  "aria-label"?: string;
  "aria-labelledby"?: string;
  initialFocus?: string;
  dismissOutside?: boolean | "backdrop";
}

export function Modal({ children, onDismiss, initialFocus, dismissOutside = true, ...props }: ModalProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    dialog.showModal();
    if (initialFocus) dialog.querySelector<HTMLElement>(initialFocus)?.focus();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, [initialFocus]);

  return (
    <dialog {...props} ref={ref} role="dialog" aria-modal="true"
      onCancel={event => { event.preventDefault(); onDismiss(); }}
      onClick={event => {
        if (!dismissOutside || event.target !== event.currentTarget) return;
        const box = event.currentTarget.getBoundingClientRect();
        if (dismissOutside !== "backdrop" || event.clientX < box.left || event.clientX > box.right ||
            event.clientY < box.top || event.clientY > box.bottom) onDismiss();
      }}
      onKeyDown={event => {
        if (event.key !== "Tab" || event.defaultPrevented) return;
        const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
          'button,input,textarea,select,video[controls],audio[controls],a[href],[tabindex]'
        )).filter(el => el.tabIndex >= 0 && !el.matches(":disabled") &&
          !el.closest("[inert]") && el.getClientRects().length && getComputedStyle(el).visibility !== "hidden");
        const first = controls[0], last = controls.at(-1);
        if (!first || !last) { event.preventDefault(); return; }
        if (event.target === (event.shiftKey ? first : last) || event.target === event.currentTarget) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        }
      }}>
      {children}
    </dialog>
  );
}
