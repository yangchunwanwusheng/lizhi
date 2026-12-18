import { HttpError } from '../api';
import { errText } from './model';

// 复盘接口不上传附件，断网时无需让用户检查文件大小。
export function reviewError(error: unknown): string {
  return error instanceof HttpError && error.status === 0
    ? '连接中断，请检查网络后重试。'
    : errText(error);
}
