const paths: Record<string, string> = {
  "01": "M3 3h7v10H3z M14 3h7v6h-7z M3 17h7v4H3z M14 13h7v8h-7z",
  "02": "M12 2 2 7l10 5 10-5z M2 12l10 5 10-5 M2 17l10 5 10-5",
  "03": "M9 5a3 3 0 016 0v6a3 3 0 01-6 0z M5 10v1a7 7 0 0014 0v-1 M12 18v4",
  "04": "M8 3v5m8-5v5 M5 8h14v3a7 7 0 01-14 0z M12 18v4",
  "05": "M8 7a4 4 0 108 0 4 4 0 10-8 0 M4 21a8 7 0 0116 0",
  "07": "M3 12a9 9 0 1018 0 9 9 0 10-18 0 M12 6v6l4 2",
  "08": "M14 2 4 14h7l-1 8 10-12h-7z",
  "09": "M3 6a9 4 0 1018 0 9 4 0 10-18 0 M3 6v12a9 4 0 0018 0V6 M3 12a9 4 0 0018 0",
  "10": "M4 20v-7 M12 20V4 M20 20V9",
  "11": "M3 4h18v5H3z M5 9v11h14V9 M10 13h4",
  "12": "M5 3h14v18H5z M9 8h6m-6 4h6m-6 4h3",
  more: "M4 12h1m6 0h2m6 0h1",
  menu: "M3 6h18M3 12h18M3 18h18",
};

export function NavIcon({ code }: { code: string }) {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={paths[code]} />
    </svg>
  );
}
