import { forgetDrafts, readDraft, writeDraft } from './draft';
import { empty, type Dossier } from './model';

/** 档案里还没保存的改动，刷新、关掉再开都接得上。保存过的投递各放各的，没保存过的只有一份。 */
export type Unsaved = {
  profile: Dossier;
  mission: string;
  /** 改动是从哪一版开始的。别的页面已经存了新版时，保存会请人比较，不会盖掉。 */
  version: string;
  base: string;
};
const place = (version: string, mission: string) => 'lz.prep.' + (version ? mission : 'new');
const BLANK = JSON.stringify(empty());

/** 和上次保存的一样，就不用留。示例不是本人写的，也不留。 */
export function keepUnsaved({ profile, mission, version, base }: Unsaved) {
  if (profile.example) return;
  const now = JSON.stringify(profile);
  const same = now === (version ? base : BLANK);
  writeDraft(place(version, mission), same ? '' : JSON.stringify({ profile, mission, version, base }));
}
/** saved给已保存的那一版。里头引用的文件后来撤回了，这份改动就作废。 */
export function heldUnsaved(saved?: { mission: string; profile: Dossier }): Unsaved | undefined {
  const key = place(saved ? 'saved' : '', saved?.mission || '');
  try {
    const held: Unsaved = JSON.parse(readDraft(key));
    if (!Array.isArray(held.profile?.projects) || (saved && !held.version)) return;
    if (saved && held.profile.material_ids?.some((id) => !saved.profile.material_ids?.includes(id))) return void writeDraft(key);
    return { ...held, profile: { ...empty(), ...held.profile } };
  } catch {
    return;
  }
}

/** 材料页里打了一半、还没整理成档案的字。 */
export type Typed = { text: string; links: string; review: boolean };
const TYPED = 'lz.prep.typed';
export function keepTyped(typed: Typed) {
  writeDraft(TYPED, typed.text || typed.links || typed.review ? JSON.stringify(typed) : '');
}
export function heldTyped(): Typed {
  try {
    const { text, links, review } = JSON.parse(readDraft(TYPED));
    return { text: String(text || ''), links: String(links || ''), review: !!review };
  } catch {
    return { text: '', links: '', review: false };
  }
}
/** 存好了，或者本人要重新开一份。 */
export const dropNew = () => forgetDrafts((key) => key === 'lz.prep.new' || key === TYPED);
