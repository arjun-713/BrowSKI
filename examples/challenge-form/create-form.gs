/**
 * Creates "30 questions, one browser agent" as a Google Form in your own account.
 *
 * Open https://script.new, replace everything there with this file and press Run.
 * The log then shows the form's address. Google asks once for access to your forms.
 *
 * A right answer is marked with `right`. Typed questions have no single right answer,
 * so they carry no points and the score only counts the other 22.
 */
const TITLE = '30 questions, one browser agent';
const DESCRIPTION =
  'Logic, maths, reading and writing. Every question needs an answer. ' +
  'The 22 questions with options are scored as soon as you submit.';

const QUESTIONS = [
  { type: 'one', ask: 'A bat and a ball cost ₹110 together. The bat costs ₹100 more than the ball. What does the ball cost?', options: ['₹1', '₹5', '₹10', '₹15'], right: ['₹5'] },
  { type: 'one', ask: 'Five machines make five parts in five minutes. How long do 100 machines need for 100 parts?', options: ['5 minutes', '20 minutes', '100 minutes', '500 minutes'], right: ['5 minutes'] },
  { type: 'short', ask: 'Unscramble these letters into something you are using right now: WESBROR' },
  { type: 'one', ask: 'Water lilies double in area every day and cover the whole lake on day 48. On which day was half of it covered?', options: ['Day 12', 'Day 24', 'Day 36', 'Day 47'], right: ['Day 47'] },
  { type: 'many', ask: 'Which of these numbers are prime?', options: ['21', '29', '39', '41', '51'], right: ['29', '41'] },
  { type: 'long', ask: 'Explain to a seven-year-old why the sky is blue. Use two sentences.' },
  { type: 'list', ask: 'The day after tomorrow is a Friday. Which day was yesterday?', options: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'], right: ['Tuesday'] },
  { type: 'one', ask: 'In a race you overtake the person in second place. Which place are you in now?', options: ['First', 'Second', 'Third', 'Fourth'], right: ['Second'] },
  { type: 'one', ask: 'All roses are flowers. Some flowers fade quickly. Does it follow that some roses fade quickly?', options: ['Yes, it follows', 'No, it does not follow', 'Yes, but only in summer', 'It follows that all roses fade quickly'], right: ['No, it does not follow'] },
  { type: 'short', ask: 'What is 17 × 24? Show your working in one line.' },
  { type: 'one', ask: 'A meeting starts at 9:45 and lasts 2 hours and 40 minutes. When does it end?', options: ['11:85', '12:15', '12:25', '12:35'], right: ['12:25'] },
  { type: 'many', ask: 'Ravi is older than Meera, and Meera is older than Sam. Which two statements are true?', options: ['Ravi is older than Sam', 'Meera is older than Ravi', 'Sam is the youngest', 'Sam is older than Meera'], right: ['Ravi is older than Sam', 'Sam is the youngest'] },
  { type: 'one', ask: 'A shop raises a ₹1,000 price by 20% and then takes 20% off. What is the price now?', options: ['₹960', '₹980', '₹1,000', '₹1,040'], right: ['₹960'] },
  { type: 'long', ask: 'A customer’s parcel is three days late and they are upset. Write them a polite reply of two sentences.' },
  { type: 'one', ask: 'Each number is double the one before: 5, 10, 20, 40. Which number comes next?', options: ['45', '50', '60', '80'], right: ['80'] },
  { type: 'one', ask: '“Great, my order is late again.” How does this customer feel?', options: ['Happy', 'Annoyed', 'Confused', 'Thankful'], right: ['Annoyed'] },
  { type: 'list', ask: 'How many months have at least 28 days?', options: ['1', '2', '11', '12'], right: ['12'] },
  { type: 'one', ask: 'A doctor gives you three tablets and says to take one every half hour. How long until you have taken all of them?', options: ['30 minutes', '1 hour', '1.5 hours', '2 hours'], right: ['1 hour'] },
  { type: 'short', ask: 'Say this in one short sentence: “We are moving the launch from Tuesday to Thursday because the payment provider is still testing.”' },
  { type: 'many', ask: 'Which of these are warning signs of a scam email?', options: ['It asks for your password', 'It says you must act within the hour', 'The sender’s address does not match the company', 'It includes today’s date'], right: ['It asks for your password', 'It says you must act within the hour', 'The sender’s address does not match the company'] },
  { type: 'one', ask: 'It is 4 pm in Mumbai. Dubai is one and a half hours behind. What time is it in Dubai?', options: ['1:00 pm', '2:30 pm', '3:30 pm', '5:30 pm'], right: ['2:30 pm'] },
  { type: 'one', ask: '“Maya gave Tara her umbrella because Tara had none.” Who has the umbrella now?', options: ['Maya', 'Tara', 'Both', 'Nobody'], right: ['Tara'] },
  { type: 'long', ask: 'Rewrite this so that it is clear and kind: “Your report is wrong, fix it ASAP.”' },
  { type: 'one', ask: 'Which sentence is correct?', options: ['Each of the reports have been checked.', 'Each of the reports has been checked.', 'Each of the reports were checked.', 'Each of the report has been checked.'], right: ['Each of the reports has been checked.'] },
  { type: 'many', ask: 'Which two of these are the same as 1.5 kg?', options: ['1,500 g', '150 g', '1 kg and 500 g', '15 g'], right: ['1,500 g', '1 kg and 500 g'] },
  { type: 'one', ask: 'Asha’s mother has three children. Two of them are called April and May. What is the third one called?', options: ['June', 'March', 'Asha', 'There is no way to know'], right: ['Asha'] },
  { type: 'short', ask: 'Invent a name for a coffee shop that is run by robots.' },
  { type: 'list', ask: 'A photo takes 4 MB. How many of them fit into 1,000 MB?', options: ['25', '250', '400', '2,500'], right: ['250'] },
  { type: 'one', ask: 'You can send only one message before your flight takes off. Who gets it?', options: ['A client whose payment page is down', 'A colleague who wants your holiday photos', 'A friend asking about lunch next month', 'The team, about a newsletter due next week'], right: ['A client whose payment page is down'] },
  { type: 'long', ask: 'Which job should people never hand to an AI agent, and why? Use two or three sentences.' },
];

function createForm() {
  const form = FormApp.create(TITLE)
    .setTitle(TITLE)
    .setDescription(DESCRIPTION)
    .setIsQuiz(true)
    .setCollectEmail(false)
    .setLimitOneResponsePerUser(false)
    .setShowLinkToRespondAgain(true)
    .setConfirmationMessage('All 30 answers received.');
  const add = {
    one: () => form.addMultipleChoiceItem(),
    many: () => form.addCheckboxItem(),
    list: () => form.addListItem(),
    short: () => form.addTextItem(),
    long: () => form.addParagraphTextItem(),
  };
  QUESTIONS.forEach((question, position) => {
    const item = add[question.type]();
    item.setTitle(`${position + 1}. ${question.ask}`).setRequired(true);
    if (!question.options) return;
    item
      .setChoices(question.options.map((text) => item.createChoice(text, question.right.includes(text))))
      .setPoints(1);
  });
  // Newer Google accounts start forms as drafts that nobody can open.
  if (form.supportsAdvancedResponderPermissions()) form.setPublished(true);
  Logger.log('Fill it in: %s', form.getPublishedUrl());
  Logger.log('Edit it: %s', form.getEditUrl());
}
