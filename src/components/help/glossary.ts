/** The app's own words, one or two plain sentences each (the Glossary page). */
export interface GlossaryEntry {
  /** Anchor on the Glossary page (#ingest-folder). */
  id: string;
  term: string;
  definition: string;
}

export const GLOSSARY: GlossaryEntry[] = [
  {
    id: 'ingest-folder',
    term: 'Ingest folder',
    definition: 'The folder where new files arrive, from a rip, a tape capture or a copy. The app looks there for files to bring into the library.',
  },
  {
    id: 'library',
    term: 'Library',
    definition: 'The folder where finished movies and shows are kept, each in its own folder under its standard name. Your media player reads from here.',
  },
  {
    id: 'inbox',
    term: 'Inbox',
    definition: 'The list of new files waiting for a decision. The app files the ones it is sure about on its own and leaves the rest here for you.',
  },
  {
    id: 'to-do',
    term: 'To-Do',
    definition: 'One list of problems found in the library, such as wrong names, missing files or possible duplicates, each with a button to fix it.',
  },
  {
    id: 'title',
    term: 'Title',
    definition: 'One movie or one show in your collection. Its files, discs and details all hang off it.',
  },
  {
    id: 'disc',
    term: 'Disc',
    definition: 'A physical DVD, Blu-ray or 4K disc you own. It can be linked to the titles on it and to the files ripped from it.',
  },
  {
    id: 'box-set',
    term: 'Box set / release',
    definition: 'A product made of several discs sold together, such as a complete series or a trilogy. The app groups those discs and shows which of their titles you have files for.',
  },
  {
    id: 'shelf',
    term: 'Shelf / location',
    definition: 'A box or binder you keep discs and tapes in, with its own ID and printed label. A disc\'s location says which one it is in.',
  },
  {
    id: 'main-feature',
    term: 'Main feature',
    definition: 'The film itself, or the episode itself, as opposed to the bonus material on the disc.',
  },
  {
    id: 'extra',
    term: 'Extra',
    definition: 'Bonus material that comes with a title: a trailer, a deleted scene, an interview, a making-of. Extras are filed with their title, sorted by kind.',
  },
  {
    id: 'standard-name',
    term: 'Standard name',
    definition: 'The folder and file name the app gives a title, such as "Alien (1979)" or "Firefly S01E02", so your media player recognizes it.',
  },
  {
    id: 'watcher',
    term: 'Watcher',
    definition: 'The part of the app that keeps an eye on the ingest folder and adds each new file to the Inbox. It can be started and stopped from Home or Settings.',
  },
  {
    id: 'rip-next',
    term: 'Rip next',
    definition: 'A flag on a disc meaning you want to rip it soon. Flagged discs are listed on the Rip page with where each one is stored.',
  },
  {
    id: 'loan',
    term: 'Loan',
    definition: 'A note that you lent a disc or tape to someone, and when. It stays on the record until you mark it returned.',
  },
  {
    id: 'possible-duplicate',
    term: 'Possible duplicate',
    definition: 'Something that looks like it is in the collection twice: a title with two main features, or two disc records with the same barcode or the same title and format.',
  },
  {
    id: 'missing-episodes',
    term: 'Missing episodes',
    definition: 'Episodes of a show that have aired but have no file in the library. Specials are not counted.',
  },
  {
    id: 'upgrade-candidate',
    term: 'Upgrade candidate',
    definition: 'A title whose files are DVD quality while you own a Blu-ray or 4K disc of it that is not ripped yet. To-Do lists these as "Better copy owned".',
  },
];
