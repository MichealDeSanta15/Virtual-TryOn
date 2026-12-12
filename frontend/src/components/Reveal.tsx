import { motion } from 'framer-motion';
import type { ReactNode } from 'react';

/** Fade-and-rise on first scroll into view. Runs once, never on the way back up. */
export function Reveal({
  children, delay = 0, y = 30, className = '',
}: {
  children: ReactNode; delay?: number; y?: number; className?: string;
}) {
  return (
    <motion.div
      className={className}
      initial={{ opacity: 0, y }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: '-90px' }}
      transition={{ duration: 0.7, delay, ease: [0.22, 1, 0.36, 1] }}
    >
      {children}
    </motion.div>
  );
}