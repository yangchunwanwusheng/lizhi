import type { InjectionKey, Ref } from 'vue'

export interface InterviewSupport {
  pause:()=>void
  guided:Ref<boolean>
  concise:Ref<boolean>
  allowSuggestions: Ref<boolean>
}
export const supportKey:InjectionKey<InterviewSupport>=Symbol('interview-support')

