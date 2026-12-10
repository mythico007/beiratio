import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage, getCommunityId, getToken, setCommunityId, setToken, type AppSettings, type CommunityChoice, type User } from "./api";
import type { AuthChallenge, AuthResult } from "./AccountControls";

export function useSession() {
  const [user, setUser] = useState<User | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [communities, setCommunities] = useState<CommunityChoice[]>([]);
  const [communityId, setActiveCommunityId] = useState<number | null>(getCommunityId());
  const [loginError, setLoginError] = useState("");
  const [loginNotice, setLoginNotice] = useState("");
  const [authChallenge, setAuthChallenge] = useState<AuthChallenge | null>(null);
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(location.hash.slice(1)).get("reset"));
  const [loading, setLoading] = useState(Boolean(getToken()));

  const refreshSession = useCallback(async () => {
    if (!getToken()) { setLoading(false); return; }
    try {
      const [currentUser, available] = await Promise.all([api<User>("/api/auth/me"), api<CommunityChoice[]>("/api/communities")]);
      const selected = available.find((community) => community.id === getCommunityId()) ?? available[0];
      setCommunities(available);
      setCommunityId(selected?.id ?? null);
      setActiveCommunityId(selected?.id ?? null);
      if (selected) setSettings(await api<AppSettings>("/api/settings"));
      setUser(currentUser);
    }
    catch (error) { setUser(null); setLoginError(errorMessage(error)); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { void refreshSession(); }, [refreshSession]);

  function clearSession() {
    setAuthChallenge(null);
    setToken(null);
    setUser(null);
    setSettings(null);
    setCommunities([]);
    setCommunityId(null);
    setActiveCommunityId(null);
  }

  async function completeLogin(result: AuthResult) {
    setAuthChallenge(null);
    setLoginError("");
    try {
      setToken(result.access_token);
      const available = await api<CommunityChoice[]>("/api/communities");
      const selected = available.find((community) => community.id === getCommunityId()) ?? available[0];
      setCommunities(available);
      setCommunityId(selected?.id ?? null);
      setActiveCommunityId(selected?.id ?? null);
      if (selected) setSettings(await api<AppSettings>("/api/settings"));
      setUser(result.user);
    } catch (error) {
      clearSession();
      setLoginError(`Anmeldung war erfolgreich, aber die Sitzung konnte nicht eingerichtet werden. Bitte erneut anmelden. ${errorMessage(error)}`);
    }
  }

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setLoginError("");
    setLoginNotice("");
    try {
      const result = await api<AuthResult | AuthChallenge>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: form.get("email"), password: form.get("password"), remember_me: form.get("remember_me") === "on" }),
      });
      if ("challenge" in result) { setAuthChallenge(result); return; }
      await completeLogin(result);
    } catch (error) { setLoginError(errorMessage(error)); }
  }

  return {
    user, setUser, settings, setSettings, communities, setCommunities, communityId, setActiveCommunityId,
    loginError, setLoginError, loginNotice, setLoginNotice, authChallenge, setAuthChallenge, resetToken, setResetToken,
    loading, setLoading, refreshSession, completeLogin, handleLogin, clearSession,
  };
}
