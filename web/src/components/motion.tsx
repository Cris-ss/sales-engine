import { motion, useMotionValue, useSpring, useTransform, type HTMLMotionProps } from "framer-motion";
import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";

export const SPRING_SNAPPY = { type: "spring" as const, stiffness: 420, damping: 32, mass: 0.8 };
export const SPRING_SMOOTH = { type: "spring" as const, stiffness: 300, damping: 30, mass: 0.9 };
export const EASE_OUT_EXPO = [0.16, 1, 0.3, 1] as const;

/** Transição suave de página ao trocar de rota. */
export function PageTransition({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <motion.div
      className={className}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.24, ease: EASE_OUT_EXPO }}
    >
      {children}
    </motion.div>
  );
}

/** Cartão com brilho radial sutil que acompanha o cursor (estilo Raycast/21st.dev, sem exagero). */
interface SpotlightProps extends HTMLMotionProps<"div"> {
  children: ReactNode;
}

export function SpotlightCard({ children, className = "", onMouseMove, ...rest }: SpotlightProps) {
  const ref = useRef<HTMLDivElement>(null);

  const handleMove = (e: MouseEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (el) {
      const rect = el.getBoundingClientRect();
      el.style.setProperty("--spot-x", `${e.clientX - rect.left}px`);
      el.style.setProperty("--spot-y", `${e.clientY - rect.top}px`);
    }
    onMouseMove?.(e);
  };

  return (
    <motion.div
      ref={ref}
      className={`spotlight ${className}`}
      onMouseMove={handleMove}
      {...rest}
    >
      {children}
    </motion.div>
  );
}

/** Contador numérico animado com mola para KPIs. */
export function AnimatedNumber({ value }: { value: number | undefined }) {
  const mv = useMotionValue(0);
  const spring = useSpring(mv, { stiffness: 120, damping: 22, mass: 0.7 });
  const formatted = useTransform(spring, (latest) => Math.round(latest).toLocaleString("pt-BR"));

  useEffect(() => {
    if (value !== undefined) mv.set(value);
  }, [value, mv]);

  if (value === undefined) return <>…</>;
  return <motion.span>{formatted}</motion.span>;
}

/** Container de cascata (stagger) para grids de cartões e KPIs. */
export const staggerContainer = {
  hidden: { opacity: 0 },
  show: {
    opacity: 1,
    transition: { staggerChildren: 0.035, delayChildren: 0.02 },
  },
};

export const staggerItem = {
  hidden: { opacity: 0, y: 10 },
  show: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.28, ease: EASE_OUT_EXPO },
  },
};
