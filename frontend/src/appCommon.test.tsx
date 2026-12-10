import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { EmptyState, Status, fileType, formatDate, formatFileSize, formatMoney, formatOwnershipShare } from "./appCommon";
import { isArea } from "./appModel";

describe("Formatierung", () => {
  it("formatiert Dateigrößen", () => {
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(1536)).toBe("1,5 KB");
    expect(formatFileSize(5 * 1024 * 1024)).toBe("5 MB");
    expect(formatFileSize("")).toBe("—");
    expect(formatFileSize(-1)).toBe("—");
  });

  it("formatiert Datum, Betrag und Miteigentumsanteil", () => {
    expect(formatDate("2026-03-05")).toBe("05.03.2026");
    expect(formatDate("kein Datum")).toBe("kein Datum");
    expect(formatMoney(123456).replace(/\s/g, " ")).toBe("1.234,56 €");
    expect(formatOwnershipShare("125.5", 1000)).toBe("125,5/1000");
    expect(formatOwnershipShare(10)).toBe("10");
  });

  it("ermittelt den Dateityp aus dem Dateinamen", () => {
    expect(fileType({ filename: "Protokoll.final.pdf" } as never)).toBe("PDF");
    expect(fileType({} as never)).toBe("—");
  });
});

describe("Bausteine", () => {
  it("zeigt Status und Leerzustand an", () => {
    render(<><Status value="Erledigt" /><EmptyState text="Keine Einträge" /></>);
    expect(screen.getByText("Erledigt")).toBeTruthy();
    expect(screen.getByText("Keine Einträge")).toBeTruthy();
  });

  it("erkennt Fachbereiche", () => {
    expect(isArea("items")).toBe(true);
    expect(isArea("dashboard")).toBe(false);
  });
});
