import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        obsidian: "#0B0F17",
        panel: "#121826",
        border: "#1F2937",
        accent: "#38BDF8",
        emeraldAccent: "#10B981",
      },
    },
  },
  plugins: [],
};

export default config;
