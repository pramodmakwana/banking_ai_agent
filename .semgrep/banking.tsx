// Test cases for .semgrep/banking.yml. Never imported; it only has to parse.
export function Unsafe({ html }: { html: string }) {
  // ruleid: raw-html-in-react
  return <div dangerouslySetInnerHTML={{ __html: html }} />;
}

export function Safe({ text }: { text: string }) {
  // ok: raw-html-in-react
  return <div>{text}</div>;
}

// ruleid: secret-exposed-to-browser
export const leaked = process.env.NEXT_PUBLIC_OPENAI_API_KEY;
// ok: secret-exposed-to-browser
export const fine = process.env.NEXT_PUBLIC_API_URL;
