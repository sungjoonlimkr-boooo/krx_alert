import type {
  MarketSnapshot,
  SlotCode,
  SnapshotManifest,
} from "../types/snapshot";

const snapshotCache = new Map<string, MarketSnapshot>();

function resolveDataUrl(relativePath: string): string {
  const base = import.meta.env.BASE_URL || "./";
  const cleanBase = base.endsWith("/") ? base : `${base}/`;
  const cleanRel = relativePath.replace(/^\/+/, "");
  return `${cleanBase}data/${cleanRel}`;
}

export async function fetchManifest(): Promise<SnapshotManifest | null> {
  try {
    const resp = await fetch(`${resolveDataUrl("manifest.json")}?t=${Date.now()}`, {
      cache: "no-cache",
    });
    if (!resp.ok) return null;
    return (await resp.json()) as SnapshotManifest;
  } catch {
    return null;
  }
}

export async function fetchLatestSnapshot(): Promise<MarketSnapshot> {
  const resp = await fetch(`${resolveDataUrl("latest.json")}?t=${Date.now()}`, {
    cache: "no-cache",
  });
  if (!resp.ok) {
    throw new Error(`스냅샷 로드 실패 (HTTP ${resp.status})`);
  }
  const snap = (await resp.json()) as MarketSnapshot;
  snapshotCache.set(`${snap.meta.date}/${snap.meta.slot}.json`, snap);
  return snap;
}

export async function fetchSlotSnapshot(
  date: string,
  slot: SlotCode
): Promise<MarketSnapshot> {
  const relKey = `${date}/${slot}.json`;
  const cached = snapshotCache.get(relKey);
  if (cached) return cached;

  const resp = await fetch(resolveDataUrl(relKey), {
    cache: "no-cache",
  });
  if (!resp.ok) {
    throw new Error(`${date} ${slot} 회차 데이터가 아직 생성되지 않았습니다.`);
  }
  const snap = (await resp.json()) as MarketSnapshot;
  snapshotCache.set(relKey, snap);
  return snap;
}
