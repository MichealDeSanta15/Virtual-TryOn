import { AnimatePresence, motion } from 'framer-motion';
import { useEffect } from 'react';
import { Shell } from './components/Shell';
import { useStore } from './lib/store';
import { Discover } from './views/Discover';
import { Lookbook } from './views/Lookbook';
import { Mirror } from './views/Mirror';
import { Studio } from './views/Studio';

export function App({ signInProblem = null }: { signInProblem?: string | null }) {
  const route = useStore(s => s.route);
  const selected = useStore(s => s.selected);
  const notify = useStore(s => s.notify);

  // A failed Google round-trip is reported once, after the redirect lands.
  useEffect(() => {
    if (signInProblem) notify(signInProblem, 'error');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signInProblem]);

  // A deep link to the studio without a garment is a dead end; say so once.
  useEffect(() => {
    if (route === 'studio' && !selected) {
      notify('Pick a garment in Discover first — the Studio renders a specific piece.', 'info');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route]);

  return (
    <Shell>
      <AnimatePresence mode="wait" initial={false}>
        <motion.div
          key={route}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -6 }}
          transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
        >
          {route === 'discover' && <Discover />}
          {route === 'mirror' && <Mirror />}
          {route === 'studio' && <Studio />}
          {route === 'lookbook' && <Lookbook />}
        </motion.div>
      </AnimatePresence>
    </Shell>
  );
}
