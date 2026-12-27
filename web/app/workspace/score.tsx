export function Score({ value, size = "" }: { value: number | null; size?: "large" | "" }) {
  const tone = value === null ? "none" : value >= 70 ? "high" : value >= 40 ? "mid" : "low";
  return <span className={`score ${tone} ${size}`} aria-label={value === null ? "Not scored" : `Score ${value} of 100`}>
    {value ?? "–"}<i aria-hidden="true"><b style={{ width: `${value ?? 0}%` }}/></i>
  </span>;
}
