import { useState } from "react";
import { Opinion } from "@/features/review/Opinion";
import type { ReviewChecks, ReviewOpinion } from "@/types/api";

/** The opinion as the Review page holds it: problems hidden until the button is pressed. */
export function StatefulOpinion({ opinion, checks, root }: { opinion: ReviewOpinion; checks: ReviewChecks; root: string }) {
  const [showProblems, setShowProblems] = useState(false);

  return (
    <Opinion
      opinion={opinion}
      checks={checks}
      root={root}
      showProblems={showProblems}
      onShowProblems={() => setShowProblems(true)}
    />
  );
}
