import { pluralEn, pluralUk } from './plural'

export type Lang = 'uk' | 'en'

/**
 * Усі тексти інтерфейсу, що їх бачить людина. Один інтерфейс на обидві мови: якщо в одній із них
 * чогось бракує, збірка (tsc) падає, а не показує порожнє місце.
 *
 * Чисті функції (describeError, describeProgress, formatWait) отримують цей обʼєкт параметром,
 * а не читають «поточну мову» з глобального стану: так їх легко перевірити для кожної мови окремо.
 */
export interface Messages {
  lang: Lang
  /** Для Intl: формат дат. */
  locale: string
  appName: string

  // Загальне
  retry: string
  loading: string
  close: string

  // Шапка й список документів
  documents: string
  signOut: string
  noDocumentsYet: string
  fragments: (n: number) => string
  deleteDocument: string
  deleteDocumentLabel: (title: string) => string
  confirmDelete: string
  deleting: string
  cancelDelete: string

  // Додавання документа
  addDocument: string
  titleField: string
  textField: string
  pickFile: string
  processing: string
  processingHint: string

  // Питання
  question: string
  questionPlaceholder: string
  questionPlaceholderDisabled: string
  scope: string
  allDocuments: string
  ask: string
  stop: string

  // Відповідь
  answerLabel: string
  citations: (n: number) => string
  openInText: (title: string) => string
  /** Цитата в лапках мови: «так» чи “так”. */
  quoted: (text: string) => string
  quoteLabel: (quote: string) => string
  loadingDocument: string
  notFoundTitle: string
  unverifiedTitle: string
  unverifiedBody: string
  stepLimitTitle: string
  stepLimitBody: (steps: number) => string
  couldNotConnect: string
  connectionLost: string

  // Хід роботи
  requestSent: string
  step: (step: number, max: number) => string
  searched: (query: string, hits: number) => string
  draftRejected: string

  // Екран коду
  gateIntro: string
  accessCode: string
  signIn: string
  checking: string
  codeWrong: string
  codeRejected: string

  // Очікування після 429
  tryAgainIn: (wait: string) => string
  canTryAgain: string
  wait: { seconds: (n: number) => string; minutes: (n: number) => string; minutesSeconds: (m: number, s: number) => string; hours: (n: number) => string; hoursMinutes: (h: number, m: number) => string }

  // Помилки
  generic: string
  genericWithCode: (status: number) => string
  fieldLabels: Record<string, string>
  fieldUnknown: string
  fieldNamed: (label: string) => string
  required: (subject: string) => string
  notEmpty: (subject: string) => string
  tooShort: (subject: string) => string
  tooLong: (subject: string, max: number | null) => string
  invalid: (subject: string) => string
  checkInput: string
  noConnection: string
  unauthorized: string
  documentGone: string
  tooLarge: string
  embeddingDown: string
  embeddingBusy: string
  serverError: string
  dailyLimit: string
  tooManyRequests: string
  streamErrors: Record<string, string>
}

export const uk: Messages = {
  lang: 'uk',
  locale: 'uk-UA',
  appName: 'Запитай документ',

  retry: 'Спробувати ще раз',
  loading: 'Завантажую…',
  close: 'Закрити',

  documents: 'Документи',
  signOut: 'Вийти',
  noDocumentsYet: 'Документів ще немає. Додайте текст нижче, і за ним можна буде ставити питання.',
  fragments: (n) => `${n} ${pluralUk(n, 'фрагмент', 'фрагменти', 'фрагментів')}`,
  deleteDocument: 'Видалити',
  deleteDocumentLabel: (title) => `Видалити «${title}»`,
  confirmDelete: 'Так, видалити',
  deleting: 'Видаляю…',
  cancelDelete: 'Ні',

  addDocument: 'Додати документ',
  titleField: 'Назва',
  textField: 'Текст',
  pickFile: 'Або виберіть файл .txt чи .md',
  processing: 'Обробляю текст…',
  processingHint: 'Ділю на фрагменти й рахую вектори: це кілька секунд.',

  question: 'Питання',
  questionPlaceholder: 'Наприклад: яка довжина Дніпра?',
  questionPlaceholderDisabled: 'Спершу додайте документ',
  scope: 'Де шукати',
  allDocuments: 'У всіх документах',
  ask: 'Запитати',
  stop: 'Зупинити',

  answerLabel: 'Відповідь',
  citations: (n) => `${n} ${pluralUk(n, 'цитата', 'цитати', 'цитат')}`,
  openInText: (title) => `${title}, відкрити в тексті`,
  quoted: (text) => `«${text}»`,
  quoteLabel: (quote) => `Цитата: «${quote}»`,
  loadingDocument: 'Завантажую документ…',
  notFoundTitle: 'У документах цього немає',
  unverifiedTitle: 'Відповідь не підтверджено цитатами',
  unverifiedBody: 'Модель навела цитати, яких немає в тексті, тож відповідь не показано.',
  stepLimitTitle: 'Модель не встигла відповісти',
  stepLimitBody: (steps) =>
    `Вона використала всі ${steps} ${pluralUk(steps, 'крок', 'кроки', 'кроків')} і не дійшла до відповіді. Спробуйте сформулювати питання конкретніше.`,
  couldNotConnect: "Не вдалося з'єднатися з сервером.",
  connectionLost: "З'єднання розірвалось, поки модель ще працювала. Відповіді нема.",

  requestSent: 'Запит надіслано',
  step: (step, max) => `Модель думає (крок ${step} із ${max})`,
  searched: (query, hits) =>
    `Шукаю: «${query}», ${
      hits === 0
        ? 'нічого не знайдено'
        : `знайдено ${hits} ${pluralUk(hits, 'фрагмент', 'фрагменти', 'фрагментів')}`
    }`,
  draftRejected: 'Цитати не пройшли перевірку, модель пробує ще раз',

  gateIntro: 'Це закритий демонстраційний сервіс. Введіть код доступу, який вам дали разом із посиланням.',
  accessCode: 'Код доступу',
  signIn: 'Увійти',
  checking: 'Перевіряю…',
  codeWrong: 'Код не підійшов. Перевірте, чи правильно ви його скопіювали.',
  codeRejected: 'Код доступу не підійшов або більше не діє. Введіть його ще раз.',

  tryAgainIn: (wait) => `Спробуйте через ${wait}.`,
  canTryAgain: 'Можна спробувати ще раз.',
  wait: {
    seconds: (n) => `${n} с`,
    minutes: (n) => `${n} хв`,
    minutesSeconds: (m, s) => `${m} хв ${s} с`,
    hours: (n) => `${n} год`,
    hoursMinutes: (h, m) => `${h} год ${m} хв`,
  },

  generic: 'Щось пішло не так. Спробуйте ще раз.',
  genericWithCode: (status) => `Щось пішло не так. Спробуйте ще раз. (код ${status})`,
  fieldLabels: { title: 'Назва', text: 'Текст', question: 'Питання', document_id: 'Документ' },
  fieldUnknown: 'Значення',
  fieldNamed: (label) => `Поле «${label}»`,
  required: (subject) => `${subject}: обов'язкове.`,
  notEmpty: (subject) => `${subject} не може бути порожнім.`,
  tooShort: (subject) => `${subject} занадто коротке.`,
  tooLong: (subject, max) =>
    max === null ? `${subject} занадто довге.` : `${subject} занадто довге (максимум ${max}).`,
  invalid: (subject) => `${subject}: некоректне значення.`,
  checkInput: 'Перевірте введені дані.',
  noConnection: "Немає зв'язку з сервером. Перевірте з'єднання й спробуйте ще раз.",
  unauthorized: 'Код доступу не підійшов або відсутній.',
  documentGone: 'Такого документа вже немає. Оновіть список.',
  tooLarge: 'Текст завеликий. Розбийте його на кілька документів.',
  embeddingDown: 'Сервіс розпізнавання тексту не відповів. Документ не збережено, спробуйте ще раз.',
  embeddingBusy: 'Сервіс розпізнавання тексту перевантажений. Зачекайте хвилину й повторіть.',
  serverError: 'Помилка на сервері. Спробуйте пізніше.',
  dailyLimit: 'Денний ліміт питань для всього сервісу вичерпано.',
  tooManyRequests: 'Забагато запитів з вашої адреси.',
  streamErrors: {
    llm_rate_limited: 'Модель зараз перевантажена. Зачекайте хвилину й спробуйте ще раз.',
    llm_refused: 'Модель відмовилась відповідати на це питання. Спробуйте сформулювати його інакше.',
    llm_truncated:
      'Відповідь обірвалась через ліміт довжини. Спробуйте поставити коротше чи вужче питання.',
    llm_invalid_output: 'Модель повернула відповідь у непридатному вигляді. Спробуйте ще раз.',
    llm_unavailable: 'Модель недоступна. Спробуйте пізніше.',
    internal_error: 'На сервері сталася помилка. Спробуйте ще раз.',
  },
}

export const en: Messages = {
  lang: 'en',
  locale: 'en-GB',
  appName: 'Ask your documents',

  retry: 'Try again',
  loading: 'Loading…',
  close: 'Close',

  documents: 'Documents',
  signOut: 'Sign out',
  noDocumentsYet: 'No documents yet. Add some text below, then you can ask questions about it.',
  fragments: (n) => `${n} ${pluralEn(n, 'chunk', 'chunks')}`,
  deleteDocument: 'Delete',
  deleteDocumentLabel: (title) => `Delete “${title}”`,
  confirmDelete: 'Yes, delete',
  deleting: 'Deleting…',
  cancelDelete: 'No',

  addDocument: 'Add a document',
  titleField: 'Title',
  textField: 'Text',
  pickFile: 'Or choose a .txt or .md file',
  processing: 'Processing the text…',
  processingHint: 'Splitting it into chunks and computing embeddings: this takes a few seconds.',

  question: 'Question',
  questionPlaceholder: 'For example: how long is the Dnieper?',
  questionPlaceholderDisabled: 'Add a document first',
  scope: 'Search in',
  allDocuments: 'All documents',
  ask: 'Ask',
  stop: 'Stop',

  answerLabel: 'Answer',
  citations: (n) => `${n} ${pluralEn(n, 'citation', 'citations')}`,
  openInText: (title) => `${title}, open in the text`,
  quoted: (text) => `“${text}”`,
  quoteLabel: (quote) => `Quote: “${quote}”`,
  loadingDocument: 'Loading the document…',
  notFoundTitle: 'Not found in the documents',
  unverifiedTitle: 'The answer could not be verified with citations',
  unverifiedBody: 'The model quoted passages that are not in the text, so the answer is not shown.',
  stepLimitTitle: 'The model ran out of steps',
  stepLimitBody: (steps) =>
    `It used all ${steps} ${pluralEn(steps, 'step', 'steps')} without reaching an answer. Try asking a more specific question.`,
  couldNotConnect: 'Could not connect to the server.',
  connectionLost: 'The connection dropped while the model was still working. There is no answer.',

  requestSent: 'Request sent',
  step: (step, max) => `The model is thinking (step ${step} of ${max})`,
  searched: (query, hits) =>
    `Searching: “${query}”, ${
      hits === 0 ? 'nothing found' : `found ${hits} ${pluralEn(hits, 'chunk', 'chunks')}`
    }`,
  draftRejected: 'The citations failed verification, the model is trying again',

  gateIntro: 'This is a private demo. Enter the access code you were given with the link.',
  accessCode: 'Access code',
  signIn: 'Sign in',
  checking: 'Checking…',
  codeWrong: 'That code did not work. Check that you copied it correctly.',
  codeRejected: 'The access code was rejected or is no longer valid. Enter it again.',

  tryAgainIn: (wait) => `Try again in ${wait}.`,
  canTryAgain: 'You can try again.',
  wait: {
    seconds: (n) => `${n} s`,
    minutes: (n) => `${n} min`,
    minutesSeconds: (m, s) => `${m} min ${s} s`,
    hours: (n) => `${n} h`,
    hoursMinutes: (h, m) => `${h} h ${m} min`,
  },

  generic: 'Something went wrong. Please try again.',
  genericWithCode: (status) => `Something went wrong. Please try again. (code ${status})`,
  fieldLabels: { title: 'Title', text: 'Text', question: 'Question', document_id: 'Document' },
  fieldUnknown: 'Value',
  fieldNamed: (label) => `The “${label}” field`,
  required: (subject) => `${subject}: required.`,
  notEmpty: (subject) => `${subject} cannot be empty.`,
  tooShort: (subject) => `${subject} is too short.`,
  tooLong: (subject, max) =>
    max === null ? `${subject} is too long.` : `${subject} is too long (maximum ${max}).`,
  invalid: (subject) => `${subject}: invalid value.`,
  checkInput: 'Check what you entered.',
  noConnection: 'Cannot reach the server. Check your connection and try again.',
  unauthorized: 'The access code was rejected or is missing.',
  documentGone: 'That document no longer exists. Refresh the list.',
  tooLarge: 'The text is too large. Split it into several documents.',
  embeddingDown: 'The text-embedding service did not respond. The document was not saved, try again.',
  embeddingBusy: 'The text-embedding service is overloaded. Wait a minute and try again.',
  serverError: 'Server error. Please try again later.',
  dailyLimit: 'The daily question limit for the whole service has been reached.',
  tooManyRequests: 'Too many requests from your address.',
  streamErrors: {
    llm_rate_limited: 'The model is overloaded right now. Wait a minute and try again.',
    llm_refused: 'The model declined to answer this question. Try rephrasing it.',
    llm_truncated: 'The answer was cut off by the length limit. Try a shorter or narrower question.',
    llm_invalid_output: 'The model returned an answer in an unusable form. Try again.',
    llm_unavailable: 'The model is unavailable. Please try again later.',
    internal_error: 'A server error occurred. Please try again.',
  },
}

export const allMessages: Record<Lang, Messages> = { uk, en }
