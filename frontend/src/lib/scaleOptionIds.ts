// Stable IDs preserve branching rules and translations across scale lengths.
export function scaleOptionIds(
  previous: readonly string[],
  ids: readonly string[],
  previousKeys: readonly string[] | undefined,
  labels: readonly string[],
  keys: readonly string[],
  generate: () => string,
): string[] {
  const semantic = (key: string) => key === "neutral" ? "neitherAgreeNorDisagree" : key;
  const byMeaning = new Map(previousKeys?.map((key, i) => [semantic(key), ids[i]] as const));
  return keys.map((key, i) => {
    // Distinct preset families may share a label without sharing its meaning.
    const id = previousKeys ? byMeaning.get(semantic(key)) : ids[previous.indexOf(labels[i])];
    return id || generate();
  });
}
