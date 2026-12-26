import {
  cloneElement,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import styles from "./Tooltip.module.css";

export type TooltipPlacement = "top" | "bottom";

interface RectLike {
  top: number;
  left: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export function computeTooltipPosition(
  trigger: RectLike,
  tooltip: Pick<RectLike, "width" | "height">,
  placement: TooltipPlacement = "top",
  viewport: { width: number; height: number } = {
    width: window.innerWidth,
    height: window.innerHeight,
  },
): { left: number; top: number; resolved: TooltipPlacement } {
  const gap = 8;
  const margin = 8;
  const above = trigger.top - gap;
  const below = viewport.height - trigger.bottom - gap;
  let resolved = placement;
  if (
    placement === "top" &&
    tooltip.height > above &&
    tooltip.height <= below
  ) {
    resolved = "bottom";
  } else if (
    placement === "bottom" &&
    tooltip.height > below &&
    tooltip.height <= above
  ) {
    resolved = "top";
  }
  const unclampedLeft =
    trigger.left + trigger.width / 2 - tooltip.width / 2;
  const left = Math.min(
    Math.max(margin, unclampedLeft),
    Math.max(margin, viewport.width - margin - tooltip.width),
  );
  const rawTop =
    resolved === "top"
      ? trigger.top - gap - tooltip.height
      : trigger.bottom + gap;
  const top = Math.min(
    Math.max(margin, rawTop),
    Math.max(margin, viewport.height - margin - tooltip.height),
  );
  return { left, top, resolved };
}

type TriggerProps = {
  "aria-describedby"?: string;
  onMouseEnter?: (event: MouseEvent<HTMLElement>) => void;
  onMouseLeave?: (event: MouseEvent<HTMLElement>) => void;
  onFocus?: (event: FocusEvent<HTMLElement>) => void;
  onBlur?: (event: FocusEvent<HTMLElement>) => void;
  onPointerDown?: (event: PointerEvent<HTMLElement>) => void;
  onKeyDown?: (event: KeyboardEvent<HTMLElement>) => void;
};

export function Tooltip({
  label,
  children,
  placement = "top",
}: {
  label: string;
  children: ReactNode;
  placement?: TooltipPlacement;
}) {
  const id = useId();
  const wrapperRef = useRef<HTMLSpanElement | null>(null);
  const tooltipRef = useRef<HTMLSpanElement | null>(null);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<{
    left: number;
    top: number;
    resolved: TooltipPlacement;
  }>({ left: 0, top: 0, resolved: placement });

  const updatePosition = useCallback(() => {
    const triggerElement = wrapperRef.current?.firstElementChild as HTMLElement | null;
    if (!triggerElement || !tooltipRef.current) return;
    const triggerRect = triggerElement.getBoundingClientRect();
    const tooltipRect = tooltipRef.current.getBoundingClientRect();
    setPosition(
      computeTooltipPosition(
        triggerRect,
        { width: tooltipRect.width, height: tooltipRect.height },
        placement,
      ),
    );
  }, [placement]);

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open, label, placement, updatePosition]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [open]);

  if (!isValidElement(children)) {
    throw new Error("Tooltip requires a single focusable trigger element");
  }
  const child = children as ReactElement<TriggerProps>;
  const existingDescribedBy = child.props["aria-describedby"];
  const describedBy = open
    ? [existingDescribedBy, id].filter(Boolean).join(" ")
    : existingDescribedBy;

  const trigger = cloneElement(child, {
    ...child.props,
    "aria-describedby": describedBy,
    onMouseEnter: (event: MouseEvent<HTMLElement>) => {
      child.props.onMouseEnter?.(event);
      setOpen(true);
    },
    onMouseLeave: (event: MouseEvent<HTMLElement>) => {
      child.props.onMouseLeave?.(event);
      setOpen(false);
    },
    onFocus: (event: FocusEvent<HTMLElement>) => {
      child.props.onFocus?.(event);
      setOpen(true);
    },
    onBlur: (event: FocusEvent<HTMLElement>) => {
      child.props.onBlur?.(event);
      setOpen(false);
    },
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      child.props.onPointerDown?.(event);
      if (event.pointerType === "touch") {
        setOpen((value) => !value);
      }
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      child.props.onKeyDown?.(event);
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
      }
    },
  });

  const tooltip = open
    ? createPortal(
        <span
          id={id}
          ref={tooltipRef}
          role="tooltip"
          data-placement={position.resolved}
          className={styles.tooltip}
          style={{ left: position.left, top: position.top }}
        >
          {label}
        </span>,
        document.body,
      )
    : null;

  return (
    <span ref={wrapperRef} className={styles.wrapper}>
      {trigger}
      {tooltip}
    </span>
  );
}
