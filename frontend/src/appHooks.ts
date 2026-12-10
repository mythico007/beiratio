import { useEffect, useState } from "react";
import { api, errorMessage, type AppSettings, type User } from "./api";
import type { MeetingAppointmentChoice, Section } from "./appModel";

function greetingForTime(date: Date) {
  const hour = date.getHours();
  if (hour >= 5 && hour < 11) return "Guten Morgen";
  if (hour >= 11 && hour < 18) return "Guten Tag";
  return "Guten Abend";
}

export function useGreeting() {
  const [greeting, setGreeting] = useState(() => greetingForTime(new Date()));
  useEffect(() => {
    const updateGreeting = () => setGreeting(greetingForTime(new Date()));
    const timer = window.setInterval(updateGreeting, 60000);
    document.addEventListener("visibilitychange", updateGreeting);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", updateGreeting);
    };
  }, []);
  return greeting;
}

export function useFontSize() {
  const [fontSize, setFontSize] = useState(() => {
    const stored = Number(localStorage.getItem("beiratio-font-size"));
    return [16, 18, 20, 24].includes(stored) ? stored : 16;
  });
  useEffect(() => {
    document.documentElement.style.fontSize = `${fontSize}px`;
    localStorage.setItem("beiratio-font-size", String(fontSize));
  }, [fontSize]);
  return [fontSize, setFontSize] as const;
}

export function useBranding() {
  const [brandingLogoUrl, setBrandingLogoUrl] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    api<{ logo_url: string | null }>("/api/branding")
      .then((branding) => { if (active) setBrandingLogoUrl(branding.logo_url); })
      .catch(() => { if (active) setBrandingLogoUrl(null); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    const favicon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (favicon) {
      favicon.href = brandingLogoUrl ?? "/favicon.svg";
      favicon.type = brandingLogoUrl ? "image/png" : "image/svg+xml";
    }
  }, [brandingLogoUrl]);
  return [brandingLogoUrl, setBrandingLogoUrl] as const;
}

export function useMeetingAppointments(section: Section, user: User | null, settings: AppSettings | null, communityId: number | null, refresh: number, showToast: (message: string) => void) {
  const [meetingAppointments, setMeetingAppointments] = useState<MeetingAppointmentChoice[]>([]);
  useEffect(() => {
    if (section !== "meetings" || !user || !settings?.permissions[user.role].appointments.view) {
      setMeetingAppointments([]);
      return;
    }
    let active = true;
    api<{ events: MeetingAppointmentChoice[]; errors: string[] }>("/api/appointments/meeting-options")
      .then(result => {
        if (!active) return;
        setMeetingAppointments(result.events);
        result.errors.forEach(showToast);
      })
      .catch(error => { if (active) showToast(errorMessage(error)); });
    return () => { active = false; };
  }, [section, user, settings, communityId, refresh]);
  return [meetingAppointments, setMeetingAppointments] as const;
}
