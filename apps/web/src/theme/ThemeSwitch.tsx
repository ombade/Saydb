import { Moon, Sun } from "lucide-react";

import { IconButton } from "@/components/ui/icon-button";
import { setTheme, useTheme } from "@/theme/theme";

export function ThemeSwitch() {
  const next = useTheme() === "dark" ? "light" : "dark";
  return (
    <IconButton
      label={`Use the ${next} theme`}
      onClick={() => {
        setTheme(next);
      }}
    >
      {next === "light" ? <Sun /> : <Moon />}
    </IconButton>
  );
}
