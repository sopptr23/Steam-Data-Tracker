// One of the four headline numbers at the top of a group's page. They sit side by side in one
// strip instead of four separate cards.
interface StatCardProps {
  label: string;
  value: string;
  note: string;
  noteClass?: string;
}

export function StatCard({ label, value, note, noteClass = "faint" }: StatCardProps) {
  return (
    <div className="stat">
      <p className="small muted">{label}</p>
      <p className="stat-value">{value}</p>
      <p className={`small ${noteClass}`}>{note}</p>
    </div>
  );
}
