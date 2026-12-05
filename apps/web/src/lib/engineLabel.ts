/**
 * An engine's name inside a sentence. "Our own call loop" is a description with a capital for
 * the start of a line; a product's name keeps its own.
 */
export function engineInSentence(label: string): string {
  return label.replace(/^Our(?=\s)/, "our");
}
