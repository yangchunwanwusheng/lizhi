import { compactSpeech, isAcknowledgement } from '../voiceFloor.ts';

// 停下来不等于说完。等多久由三件事一起定：这句话说完没有，这一问通常要讲多久，
// 本人在这一场里停顿的习惯。只用本场听到的，离开页面就没了。

export type Wait = {
  /** 明显只说了半句，先不交卷。 */
  half: boolean;
  /** 面试官最早什么时候出声，应声也算。从末音算起，单位毫秒，0表示不另外等。 */
  speak: number;
};

// 停在这些词上，后面一定还有话。听写会给半句补上句号，所以不看标点，只看最后这几个字。
const HALF = new RegExp(
  '(?:' +
    [
      // 整个小句只有“肯定是”“这个一直是”，是在回答是不是。拿不准的都不算半句：交了卷后面的话也接得住，干等六秒接不回来。
      '(?<!^|^就|不|也|都|应该|可能|好像|大概|确实|算|真|觉得|^(?:[这那][个些]?|对|嗯)?' +
        '(?:肯定|当然|一直|基本上?|本来就?|的确|绝对|不?一定|大部分|多半|不?完?全|几乎|差不多|估计))是',
      '(?:但|而且|并且|所以|因此|如果|假如|虽然|尽管|即使|以及|或者|首先|其次|另外|此外|由于|为了|关于|对于|至于|(?<!不|都)包括|例如|比如说)',
      '^(?:然后)?(?:不过|通过|同时|最后|接着|按照|根据)',
      '(?:在于|(?:出|放|写|跑|体现|集中|卡|部署|用|花|落)在)',
      '(?<![一二两三几])把|被|让',
      '(?<![服遵听顺])从',
      '(?:交|发|传|送|返回|留|转|分配|提供|反馈)给',
      '(?:作|改|设|分|称|变|(?<![这那][么样])认)为|(?<![这那][么样]|[不没也])觉得',
      // “求和”是说完了，“请求和”“需求和”不是。
      '(?<![饱缓温平柔总共之]|平方|加权|(?<![请需要诉])求)和|跟|(?<![参给赋])与',
      '非常|(?<!得)很|更加|越来越|的话',
    ].join('|') +
    ')$',
);
// 英文只认句尾的连接词、介词和冠词。“I think so”“I did that”“Plan A”是说完了的。
const HALF_EN = /(?:^|\s)(?:and|but|because|or|the|to|of|with|which|(?<!\b(?:think|hope|guess|do|did|or) )so|(?<!\b(?:do|did|like|after|about|for|with|of) )that)$/i;
// 自己说了讲完，就不必再多等。
const CLOSING = /(?:就(?:是)?这(?:样|些)了?|以上|谢谢(?:您|你|大家|面试官)?|(?:说|讲|介绍|回答)完了|没有?了|完毕)$/;

const lastClause = (text: string) => text.replace(/[，。！、：；,.:;!…\s]+$/, '').split(/[，。、：；,.:;!！?？]/).at(-1)!.trim();

/** 按每秒四个字估，英文一个词算两个字。 */
export function spokenSeconds(text: string) {
  return ((text.match(/[一-鿿]/g)?.length ?? 0) + 2 * (text.match(/[a-z0-9]+/gi)?.length ?? 0)) / 4;
}

// 每一声都整段吃掉，长长一串“ummm”才只有一种拆法，不会把页面卡住。
const HUM = '嗯|呃|啊|哦|u[mh]+(?![mh])|er+m*(?![rm])|hm+(?!m)|m{2,}(?!m)|well|so';
const HUMS = new RegExp(`^(?:${HUM})+$`, 'i');
const FILLERS = new RegExp(`^(?:${HUM}|那个|这个|就是|然后|所以|那|就|ok(?:ay)?|yeah)*$`, 'i');

/** 只出了一声，还没开始答。“啊？”是在问，不算。 */
export function isHum(text: string) {
  return !/[？?]\s*$/.test(text) && HUMS.test(compactSpeech(text));
}

/** 这几个字没有内容，只说明人还在想。 */
export function isFiller(text: string) {
  return isAcknowledgement(text) || FILLERS.test(compactSpeech(text));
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
  private habit() {
    const recent = this.pauses.filter((p) => p.answer > this.answers - 3);
    if (recent.length < 2 && !recent.some((p) => p.cut)) return 0;
    const usual = recent.map((p) => p.ms).sort((a, b) => a - b)[Math.floor(recent.length * 0.75)];
    return Math.min(6000, Math.round(usual * 1.3 + 400));
  }

  /** expected是这一问通常至少要讲多少秒，没有把握就给0。 */
  wait(answer: string, expected = 0): Wait {
    const last = lastClause(answer), seconds = spokenSeconds(answer);
    if (HALF.test(last) || HALF_EN.test(last) || /\sa$/.test(last) || /[，,、：:；;]\s*$/.test(answer)) return { half: true, speak: 6800 };
    // 交了卷也接得住后面的话。所以多等的这段时间只推迟面试官开口，不推迟交卷，正好用来想下一问。
    const speak = CLOSING.test(last) ? 0 : Math.max(this.habit(), seconds < expected ? 4300 : 0);
    return { half: false, speak: Math.max(speak, seconds <= 3 ? 0 : 3200) };
  }
}
