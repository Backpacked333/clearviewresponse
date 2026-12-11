// Offline "which room?" resolver: turns what a caller says ("my son's room upstairs, at the back")
// into ranked rooms of the building, each with a short reason. No network, no model.

import type { Building, Floor, Room, RoomType } from './types';

export interface Candidate {
  room: Room;
  floor: Floor;
  score: number;
  reason: string;
}

const NUMBERS: Record<string, string> = {
  one: '1', two: '2', three: '3', four: '4', five: '5', six: '6',
  first: '1', second: '2', third: '3', fourth: '4', fifth: '5', sixth: '6',
  '1st': '1', '2nd': '2', '3rd': '3', '4th': '4', '5th': '5', '6th': '6',
};

/** Words people use for a kind of room -> room types in the building model. */
const TYPES: { re: RegExp; types: RoomType[]; name: string }[] = [
  { re: /\b(bed ?rooms?|kids? rooms?|sons? rooms?|daughters? rooms?|childs? rooms?|childrens rooms?|boys? rooms?|girls? rooms?|guest rooms?|spare rooms?|nursery|babys? rooms?|master|primary|my room|our room|her room|his room|their room)\b/, types: ['bedroom'], name: 'bedroom' },
  { re: /\b(bath ?rooms?|bath|restrooms?|toilets?|washrooms?|powder rooms?|loo|lavatory|wc|shower|tub)\b/, types: ['bathroom', 'half_bath'], name: 'bathroom' },
  { re: /\b(kitchen|kitchenette)\b/, types: ['kitchen'], name: 'kitchen' },
  { re: /\b(living rooms?|front rooms?|sitting rooms?|parlou?r)\b/, types: ['living'], name: 'living room' },
  { re: /\b(family rooms?|den|tv rooms?|lounge|great rooms?|media rooms?)\b/, types: ['family', 'living'], name: 'family/living room' },
  { re: /\b(dining( rooms?)?)\b/, types: ['dining'], name: 'dining room' },
  { re: /\b(garage|carport)\b/, types: ['garage'], name: 'garage' },
  { re: /\b(laundry|utility|furnace rooms?|boiler|mechanical)\b/, types: ['laundry', 'utility'], name: 'utility/laundry' },
  { re: /\b(closets?|wardrobe|walk in)\b/, types: ['closet', 'pantry'], name: 'closet' },
  { re: /\b(hall|hallway|corridor|landing)\b/, types: ['hallway'], name: 'hallway' },
  { re: /\b(foyer|entry|entryway|front hall)\b/, types: ['foyer', 'mudroom'], name: 'entry' },
  { re: /\b(office|study)\b/, types: ['office'], name: 'office' },
  { re: /\b(rec rooms?|recreation|game rooms?|play ?rooms?|bar)\b/, types: ['rec_room', 'family'], name: 'rec room' },
  { re: /\b(storage|store ?rooms?|unfinished)\b/, types: ['storage', 'unfinished'], name: 'storage' },
  { re: /\b(pantry)\b/, types: ['pantry'], name: 'pantry' },
  { re: /\b(sunroom|sun room|porch)\b/, types: ['sunroom'], name: 'sunroom' },
  { re: /\b(attic)\b/, types: ['attic'], name: 'attic' },
];

const SIDES: { re: RegExp; word: string; opposite: string }[] = [
  { re: /\b(front)\b/, word: 'front', opposite: 'back' },
  { re: /\b(back|rear)\b/, word: 'back', opposite: 'front' },
  { re: /\b(left)\b/, word: 'left', opposite: 'right' },
  { re: /\b(right)\b/, word: 'right', opposite: 'left' },
  { re: /\b(middle|center|centre)\b/, word: 'center', opposite: '' },
  { re: /\b(corner)\b/, word: 'corner', opposite: '' },
];

/** Words too generic to identify a room by its features ("window over the back yard"). */
const GENERIC = new Set(['back', 'front', 'left', 'right', 'over', 'side', 'door', 'doors', 'window', 'windows', 'room', 'with', 'facing', 'yard', 'wall', 'floor', 'near', 'from', 'into', 'onto']);

export function normalize(text: string): string {
  return text
    .toLowerCase()
    .replace(/['’]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .split(' ')
    .map((w) => NUMBERS[w] ?? w)
    .join(' ')
    .trim();
}

type FloorHint = { test: (f: Floor) => boolean; name: string } | null;

function floorHint(t: string, b: Building): FloorHint {
  const levels = b.floors.map((f) => f.level);
  const hasUpper = levels.some((l) => l >= 1);
  if (/\b(basement|cellar|lower level|downstairs basement)\b/.test(t)) return { test: (f) => f.level < 0, name: 'basement' };
  if (/\b(upstairs|up stairs|2 floor|upper (floor|level)|top floor|upper)\b/.test(t)) return { test: (f) => f.level >= 1, name: 'upstairs' };
  if (/\b(main (floor|level)|1 floor|ground (floor|level)|entry level)\b/.test(t)) return { test: (f) => f.level === 0, name: 'main floor' };
  if (/\b(downstairs|down stairs)\b/.test(t)) {
    return hasUpper ? { test: (f) => f.level === 0, name: 'downstairs' } : { test: (f) => f.level < 0, name: 'downstairs' };
  }
  return null;
}

/** Rooms that match a free-text description, best first. */
export function resolveRoom(text: string, building: Building, limit = 5): Candidate[] {
  const t = normalize(text);
  if (!t) return [];
  const words = new Set(t.split(' '));
  const fh = floorHint(t, building);
  const typeHits = TYPES.filter((x) => x.re.test(t));
  const wantPrimary = /\b(master|primary|main bedroom|parents? (bed)?room)\b/.test(t);
  const numbers = [...words].filter((w) => /^\d$/.test(w));
  const sides = SIDES.filter((s) => s.re.test(t));
  const relations: { kind: 'above' | 'under'; target: string }[] = [];
  for (const m of t.matchAll(/\b(above|over|on top of|under|below|beneath|underneath) (the )?([a-z0-9]+)/g)) {
    const kind = /above|over|on top/.test(m[1]) ? 'above' : 'under';
    relations.push({ kind, target: m[3] });
  }
  const stairsTop = /\b(top of the stairs|top of stairs|at the top|upstairs landing)\b/.test(t);
  const stairsBottom = /\b(bottom of the stairs|bottom of stairs|foot of the stairs)\b/.test(t);
  const byStairs = /\b(by|near|next to) the stairs\b/.test(t);
  const outsideDoor = /\b(outside door|back door|side door|door to (the )?(outside|yard|deck|garage))\b/.test(t);

  const out: Candidate[] = [];
  for (const floor of building.floors) {
    for (const room of floor.rooms) {
      let score = 0;
      const why: string[] = [];
      const label = normalize(room.label);
      const desc = normalize(room.descriptor ?? '');
      const feats = room.features.map(normalize);

      if (label && (` ${t} `.includes(` ${label} `) || (label.length > 4 && t.includes(label)))) {
        score += 5;
        why.push(`"${room.label}"`);
      }
      if (typeHits.length) {
        const hit = typeHits.find((x) => x.types.includes(room.type));
        if (hit) {
          score += 3;
          if (!why.length) why.push(hit.name);
        } else score -= 1;
      }
      const labelNum = label.match(/\b(\d)\b/)?.[1];
      if (numbers.length && labelNum) {
        if (numbers.includes(labelNum)) {
          score += 2;
          if (!why.some((w) => w.startsWith('"'))) why.push(`#${labelNum}`);
        } else score -= 2;
      }
      if (wantPrimary && /\b(primary|master)\b/.test(label)) {
        score += 3;
        why.push('primary');
      }
      if (fh) {
        if (fh.test(floor)) {
          score += 2;
          why.push(fh.name);
        } else score -= 4;
      }
      for (const s of sides) {
        if (new RegExp(`\\b${s.word}\\b`).test(desc)) {
          score += 1;
          why.push(s.word);
        } else if (s.opposite && new RegExp(`\\b${s.opposite}\\b`).test(desc)) score -= 1;
      }
      for (const r of relations) {
        const hit = desc.match(new RegExp(`\\b${r.kind} the ${r.target}\\b( room| bath| floor)?`));
        if (hit) {
          score += 3;
          why.push(hit[0].replace(' the ', ' '));
        }
      }
      if (stairsTop && desc.includes('top of the stairs')) {
        score += 2;
        why.push('top of stairs');
      }
      if (stairsBottom && desc.includes('bottom of the stairs')) {
        score += 2;
        why.push('bottom of stairs');
      }
      if (byStairs && /stairs/.test(desc)) {
        score += 1;
        why.push('by stairs');
      }
      if (outsideDoor && desc.includes('outside door')) {
        score += 1;
        why.push('outside door');
      }
      for (const f of feats) {
        const key = f.split(' ').filter((w) => w.length > 3 && !GENERIC.has(w));
        if (key.some((w) => words.has(w))) {
          score += 2;
          why.push(f);
          break;
        }
      }
      if (score > 0) out.push({ room, floor, score, reason: why.join(' · ') });
    }
  }
  out.sort((a, b) => b.score - a.score || b.room.confidence - a.room.confidence);
  const best = out[0]?.score ?? 0;
  // Drop the long tail: keep candidates reasonably close to the best one.
  return out.filter((c) => c.score >= Math.max(2, best - 4)).slice(0, limit);
}
