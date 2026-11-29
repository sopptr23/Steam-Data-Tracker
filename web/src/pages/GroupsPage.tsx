// The home page: a grid of cards that starts with "+ New group" (Figma: B1 · Groups).
import { Link } from "react-router-dom";
import { api } from "../api";
import { ErrorBox, Tags } from "../components/ui";
import { joinNames } from "../format";
import type { GroupCard } from "../types";
import { useLoad, usePageTitle } from "../useLoad";

function NewGroupTile() {
  return (
    <Link to="/new" className="tile">
      <span className="title-page" aria-hidden="true">
        +
      </span>
      <span className="body-strong">New group</span>
      <span className="small muted">Pick 2 to 10 games you like</span>
    </Link>
  );
}

function GroupCardLink({ group }: { group: GroupCard }) {
  return (
    <Link to={`/groups/${group.slug}`} className="card group-card">
      <h2 className="subheading">{group.name}</h2>
      <p className="small muted">{group.game_count} games</p>
      {group.top_tags.length > 0 && <Tags labels={group.top_tags} />}
      {group.seed_names.length > 0 && <p className="small faint">From {joinNames(group.seed_names)}</p>}
    </Link>
  );
}

export function GroupsPage() {
  usePageTitle("Groups");
  const { data, error, loading } = useLoad(api.groups, "groups");
  return (
    <main className="page">
      <div className="content">
        <header className="header">
          <h1 className="title-page">Groups</h1>
          <p className="muted">Each group is a set of similar games we track every day.</p>
        </header>
        {error && <ErrorBox message={`Couldn't load your groups: ${error}`} />}
        <div className="grid">
          <NewGroupTile />
          {data?.map((group) => (
            <GroupCardLink key={group.slug} group={group} />
          ))}
        </div>
        {loading && <p className="small muted">Loading your groups...</p>}
      </div>
    </main>
  );
}
