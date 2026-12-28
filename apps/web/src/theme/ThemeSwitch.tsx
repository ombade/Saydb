import { Moon, Sun } from "lucide-react";

import { IconButton } from "@/components/ui/icon-button";
import { revealTheme, useTheme } from "@/theme/theme";

export function ThemeSwitch() {
  const next = useTheme() === "dark" ? "light" : "dark";
  return (
    <IconButton
      label={`Use the ${next} theme`}
      onClick={(event) => {
        revealTheme(next, event.currentTarget);
      }}
    >
      {next === "light" ? <Sun /> : <Moon />}
    </IconButton>
  );
}
