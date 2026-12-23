import { AnswerText } from "./AnswerText";

/** The answer as soon as the agent has it. It gets no stamp until the runtime's check is done. */
export function ProposedAnswer({ text }: { text: string }) {
  return (
    <section className="result-card" aria-label="Answer being checked">
      <div className="tear" aria-hidden="true" />
      <AnswerText text={text} />
      <p className="answer-checking">Not checked yet. That takes a few seconds.</p>
    </section>
  );
}
