import {
  ChartColumn,
  Code,
  Copy,
  Image,
  Palette,
  Pencil,
  RectangleHorizontal,
  SquareTerminal,
  Table2,
  Trash2,
} from "lucide-react";

import { KINDS } from "@/dashboards/builder/kinds";
import { ColourItems, MenuItem, MenuLine, OptionsMenu, SubMenu } from "@/dashboards/page/MenuParts";
import type { ChartKind } from "@/dashboards/types";

const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** Changes to one chart. Left out for someone who may only look. */
export interface CardEdits {
  rename: () => void;
  changeKind: (kind: ChartKind) => void;
  /** Null for a kind that has no colours to pick. */
  changeColour: ((colour: number) => void) | null;
  toggleFullWidth: () => void;
  /** Null when the dashboard is full. */
  duplicate: (() => void) | null;
  remove: () => void;
}

export function CardOptions({
  title,
  kinds,
  colour,
  isFullWidth,
  asTable,
  edits,
  onToggleTable,
  onShowSql,
  onOpenSql,
  onSaveImage,
}: {
  title: string;
  /** The other kinds this chart can be. */
  kinds: ChartKind[];
  /** The palette colour of the first series, from 1. */
  colour: number;
  isFullWidth: boolean;
  asTable: boolean;
  edits: CardEdits | null;
  /** Null for a chart that is a table already, or has no data. */
  onToggleTable: (() => void) | null;
  onShowSql: () => void;
  onOpenSql: () => void;
  /** Null when there is no picture to save. */
  onSaveImage: (() => void) | null;
}) {
  return (
    <OptionsMenu label={`Options for ${title}`} className="-my-1 -mr-1.5 size-7 print:hidden">
      {edits ? (
        <>
          <MenuItem Icon={Pencil} onSelect={edits.rename}>
            Rename
          </MenuItem>
          {kinds.length > 0 ? (
            <SubMenu Icon={ChartColumn} label="Change type">
              {kinds.map((kind) => (
                <MenuItem
                  key={kind}
                  Icon={KINDS[kind].Icon}
                  onSelect={() => {
                    edits.changeKind(kind);
                  }}
                >
                  {sentence(KINDS[kind].name)}
                </MenuItem>
              ))}
            </SubMenu>
          ) : null}
          {edits.changeColour ? (
            <SubMenu Icon={Palette} label="Colour">
              <ColourItems chosen={colour} onChoose={edits.changeColour} />
            </SubMenu>
          ) : null}
          <MenuItem Icon={RectangleHorizontal} onSelect={edits.toggleFullWidth}>
            {isFullWidth ? "Half width" : "Full width"}
          </MenuItem>
          <MenuLine />
        </>
      ) : null}
      {onToggleTable ? (
        <MenuItem Icon={asTable ? ChartColumn : Table2} onSelect={onToggleTable}>
          {asTable ? "Show as chart" : "Show as table"}
        </MenuItem>
      ) : null}
      <MenuItem Icon={Code} onSelect={onShowSql}>
        Show SQL
      </MenuItem>
      <MenuItem Icon={SquareTerminal} onSelect={onOpenSql}>
        Open in SQL editor
      </MenuItem>
      {onSaveImage ? (
        <MenuItem Icon={Image} onSelect={onSaveImage}>
          Save as image
        </MenuItem>
      ) : null}
      {edits ? (
        <>
          <MenuLine />
          <MenuItem Icon={Copy} disabled={!edits.duplicate} onSelect={() => edits.duplicate?.()}>
            Duplicate
          </MenuItem>
          <MenuItem Icon={Trash2} danger onSelect={edits.remove}>
            Remove
          </MenuItem>
        </>
      ) : null}
    </OptionsMenu>
  );
}
