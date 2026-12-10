import { afterEach, describe, expect, it, vi } from "vitest";
import { alphabetic, api, authHeaders, defaultStatusColor, errorMessage, getCommunityId, getToken, setCommunityId, setToken, statusKind, validateDocumentUpload } from "./api";

afterEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

describe("Sitzungsdaten", () => {
  it("speichert und entfernt Token und WEG-Auswahl", () => {
    setToken("abc");
    setCommunityId(7);
    expect(getToken()).toBe("abc");
    expect(getCommunityId()).toBe(7);
    setToken(null);
    setCommunityId(null);
    expect(getToken()).toBeNull();
    expect(getCommunityId()).toBeNull();
  });

  it("sendet Token und WEG-Kennung als Header", () => {
    setToken("abc");
    setCommunityId(3);
    const headers = authHeaders();
    expect(headers.get("Authorization")).toBe("Bearer abc");
    expect(headers.get("X-Community-ID")).toBe("3");
  });

  it("sendet ohne Anmeldung keine Header", () => {
    expect(authHeaders().has("Authorization")).toBe(false);
    expect(authHeaders().has("X-Community-ID")).toBe(false);
  });
});

describe("Status und Sortierung", () => {
  it("ordnet Status Farbtypen zu", () => {
    expect(statusKind("Überfällig")).toBe("danger");
    expect(statusKind("Offen")).toBe("warning");
    expect(statusKind("Erledigt")).toBe("success");
    expect(statusKind("Unbekannt")).toBe("neutral");
    expect(defaultStatusColor("Erledigt").text).toBe("#438464");
  });

  it("sortiert deutsch, ohne Groß-/Kleinschreibung und numerisch", () => {
    expect(["Zaun", "ärger", "Haus 10", "Haus 2", "abc"].sort(alphabetic)).toEqual(["abc", "ärger", "Haus 2", "Haus 10", "Zaun"]);
  });
});

describe("Fehler und Anfragen", () => {
  it("liefert Fehlertexte oder einen Standardhinweis", () => {
    expect(errorMessage(new Error("Kaputt"))).toBe("Kaputt");
    expect(errorMessage("x")).toContain("CLIENT-001");
  });

  it("meldet eine ungültige JSON-Antwort mit Kontext", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>", { status: 200 })));
    await expect(api("/api/test?x=1")).rejects.toThrow(/RESPONSE-001 · HTTP 200 · GET \/api\/test\]/);
    vi.unstubAllGlobals();
  });

  it("gibt bei 204 undefined zurück", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(api("/api/leer", { method: "DELETE" })).resolves.toBeUndefined();
    vi.unstubAllGlobals();
  });
});

describe("Dokument-Upload", () => {
  const file = (bytes: number) => ({ size: bytes }) as File;

  it("lehnt Dateien über dem Serverlimit ab", async () => {
    const request = (async () => ({ max_document_mib: 1 })) as typeof api;
    await expect(validateDocumentUpload(file(1024 * 1024 + 1), request)).rejects.toThrow("maximal 1 MiB");
    await expect(validateDocumentUpload(file(1024 * 1024), request)).resolves.toBeUndefined();
  });

  it("verwendet 50 MiB bei ungültigem Limit", async () => {
    const request = (async () => ({ max_document_mib: 999 })) as typeof api;
    await expect(validateDocumentUpload(file(51 * 1024 * 1024), request)).rejects.toThrow("maximal 50 MiB");
  });
});
