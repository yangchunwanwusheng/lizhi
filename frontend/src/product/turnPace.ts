import { compactSpeech, isAcknowledgement } from '../voiceFloor.ts';

// 停下来不等于说完。等多久由三件事一起定：这句话说完没有，这一问通常要讲多久，
// 本人在这一场里停顿的习惯。只用本场听到的，离开页面就没了。

/** 都从末音算起，单位毫秒。0表示照常，不另外等。 */
export type Wait = {
  /** 至少静这么久才交卷。 */
  submit: number;
  /** 从这时起可以先备追问，太早多半白做。 */
  prepare: number;
  /** 面试官最早什么时候出声，应声也算。 */
  speak: number;
  /** 明显只说了半句。 */
  half: boolean;
};

// 停在这些词上，后面一定还有话。听写会给半句补上句号，所以不看标点，只看最后这几个字。
const HALF = new RegExp(
  '(?:' +
    [
      '(?<!^|^就|不|也|都|应该|可能|好像|大概|确实|算|真)是',
      '(?:但|而且|并且|所以|因此|如果|假如|虽然|尽管|即使|以及|或者|首先|其次|另外|此外|由于|为了|关于|对于|至于|(?<!不|都)包括|例如|比如说)',
      '(?:^|[，,])(?:不过|通过|同时|最后|接着|按照|根据)',
      '(?:在于|(?:出|放|写|跑|体现|集中|卡|部署|用|花|落)在)',
      '(?<![一二两三几])把|被|让',
      '(?<![服遵听顺])从',
      '(?:交|发|传|送|返回|留|转|分配|提供|反馈)给',
      '(?:作|改|设|分|称|变|认)为|觉得',
      '(?<![饱缓温平柔总共])和|跟|(?<![参给赋])与',
      '非常|(?<!得)很|更加|越来越|的话',
    ].join('|') +
    ')$',
);
// 自己说了讲完，就不必再多等。
const CLOSING = /(?:就(?:是)?这(?:样|些)了?|以上|谢谢(?:您|你|大家|面试官)?|(?:说|讲|介绍|回答)完了|没有?了|完毕)$/;

const lastClause = (text: string) => text.replace(/[，。！、：；,.:;!…\s]+$/, '').split(/[，。、：；,.:;!！?？]/).at(-1)!.trim();

/** 按每秒四个字估，英文一个词算两个字。 */
export function spokenSeconds(text: string) {
  return ((text.match(/[一-鿿]/g)?.length ?? 0) + 2 * (text.match(/[a-z0-9]+/gi)?.length ?? 0)) / 4;
}

/** 这几个字没有内容，只说明人还在想。 */
export function isFiller(text: string) {
  return isAcknowledgement(text) || /^(?:嗯|呃|啊|哦|那个|这个|就是|然后|所以|那|就)*$/.test(compactSpeech(text));
}

export class TurnPace {
  private answers = 0;
  private pauses: { answer: number; ms: number; cut: boolean }[] = [];

  /** 停了一会儿又接着说。cut表示停的时候已经交了卷，说明那次等得不够。 */
  resumed(ms: number, cut = false) {
    if (ms < 1000) return;
    this.pauses.push({ answer: this.answers, ms, cut });
    if (this.pauses.length > 8) this.pauses.shift();
  }

  answered() {
    this.answers++;
  }

  // 只看最近三答。常停的人多等，后来答得干脆了就恢复。偶尔停一次不算。
  private habit(enough = 2) {
    const recent = this.pauses.filter((p) => p.answer > this.answers - 3);
    if (recent.length < enough && !recent.some((p) => p.cut)) return 0;
    const usual = recent.map((p) => p.ms).sort((a, b) => a - b)[Math.floor(recent.length * 0.75)];
    return Math.min(6000, Math.round(usual * 1.3 + 400));
  }

  /** expected是这一问通常至少要讲多少秒，没有把握就给0。wasted表示这一答里备了两份追问都白备了。 */
  wait(answer: string, expected = 0, wasted = false): Wait {
    const last = lastClause(answer);
    if (HALF.test(last) || /[，,、：:；;]\s*$/.test(answer))
      return { submit: 6000, prepare: 6000, speak: 6800, half: true };
    let submit = 0, prepare = 0;
    if (!CLOSING.test(last)) {
      // 一停就备，追问才能早出声。总是备了又接着说，剩下的一份留到停得比平时久再用。
      submit = wasted ? Math.max(3200, this.habit(1)) : this.habit();
      prepare = wasted ? submit - 1000 : 0;
      if (spokenSeconds(answer) < expected) {
        submit = Math.max(submit, 3500);
        prepare = Math.max(prepare, 1500);
      }
    }
    const brief = !submit && spokenSeconds(answer) <= 3;
    return { submit, prepare, speak: brief ? 0 : Math.max(2600, submit + 800), half: false };
  }
}
