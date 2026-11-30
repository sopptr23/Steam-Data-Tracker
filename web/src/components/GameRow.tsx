// One game (or tag) in a list, with a button on the right. Used for search results ("Add") and
// for "Your picks" ("Remove"). Matches the "Search Result" component in Figma.
import type { ReactNode } from "react";

interface GameRowProps {
  name: string;
  detail?: string;
  action: ReactNode;
}

export function GameRow({ name, detail, action }: GameRowProps) {
  return (
    <div className="game-row">
      <div className="game-row-text">
        <p className="body-strong" title={name}>
          {name}
        </p>
        {detail && <p className="small muted">{detail}</p>}
      </div>
      {action}
    </div>
  );
}
