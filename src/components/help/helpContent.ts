import type { HelpItem } from './HelpPanel';

/**
 * "How this works" for each workflow page: a few plain steps, written from what the page does.
 * Shown collapsed under the page title (PageHelp).
 */
export type HelpPage = 'inbox' | 'rip' | 'titles' | 'discs' | 'shelves' | 'todo' | 'activity';

export const HOW_THIS_WORKS_TITLE = 'How this works';

export const PAGE_HELP: Record<HelpPage, HelpItem[]> = {
  inbox: [
    {
      primary: 'New files land here',
      secondary: 'The watcher finds new files in the ingest folder and the app tries to match each one to a movie or show. Files it is sure about are filed on their own; the rest wait here for you.',
    },
    {
      primary: 'Check the suggested match',
      secondary: 'Each file shows what the app thinks it is and why. Accept it to file it into the library under its standard name.',
    },
    {
      primary: 'Fix a wrong match',
      secondary: 'Assign manually lets you search for the right movie or show, and pick the season and episode.',
    },
    {
      primary: 'Ignore what you do not want',
      secondary: 'Ignored files leave the list. You can put them back from Activity.',
    },
    {
      primary: 'Work a folder at a time',
      secondary: 'Group by folder lists the files folder by folder, so a whole disc or season can be accepted at once.',
    },
    {
      primary: 'Confirm what was ripped',
      secondary: 'Episodes and extras from a disc rip wait under Rips to confirm. Check each episode number, or the type and name of each extra, then confirm to file it.',
    },
  ],
  rip: [
    {
      primary: 'Read the disc',
      secondary: 'Put a DVD or Blu-ray in the ripper\'s drive and click Read disc. The app lists the titles on it, with their length and size.',
    },
    {
      primary: 'Choose what to keep',
      secondary: 'In Configure, say whether it is a movie or a show, find it, and tick the titles to copy: the main feature, the episodes or the extras.',
    },
    {
      primary: 'Watch it rip',
      secondary: 'Monitor shows each rip while it runs. You can leave the page; the rip carries on.',
    },
    {
      primary: 'Send the files to the Inbox',
      secondary: 'When a rip is done, Results lists its files. They go to the Inbox, where they are filed into the library.',
    },
    {
      primary: 'Rip next',
      secondary: 'Discs flagged for Rip next, from the phone app or from Discs & Tapes, are listed at the top with where each one is stored.',
    },
  ],
  titles: [
    {
      primary: 'Every movie and show',
      secondary: 'Each title you have recorded is here, with its poster and the number of files you have for it.',
    },
    {
      primary: 'Find a title',
      secondary: 'The tabs switch between movies, shows and the other kinds. Search and the filter narrow the list, for example to titles with no files yet.',
    },
    {
      primary: 'Open a title',
      secondary: 'Its page shows the files, episodes, discs and details, and lets you fix names, matches and artwork.',
    },
    {
      primary: 'Add a title',
      secondary: 'Add title looks a movie or show up online and saves it, so new files can be matched to it.',
    },
    {
      primary: 'Library files',
      secondary: 'The Library files tab lists every file in the library folder, whether or not it belongs to a title.',
    },
  ],
  discs: [
    {
      primary: 'What you own',
      secondary: 'Discs and Tapes list the physical copies you have, with their format, where each one is stored and whether it has been ripped.',
    },
    {
      primary: 'Add discs',
      secondary: 'New Disc adds one; Add several records a stack quickly. Ripping a disc adds it too.',
    },
    {
      primary: 'Narrow the list',
      secondary: 'Filter by location, by discs that still need ripping, or by what is lent out.',
    },
    {
      primary: 'Box sets',
      secondary: 'Box sets & files groups the discs of one release and shows which of its titles have files in the library.',
    },
    {
      primary: 'Look after each disc',
      secondary: 'A disc\'s row can add it to Rip next. Edit changes where it is stored or records that you lent it out, and its page links it to its titles.',
    },
  ],
  shelves: [
    {
      primary: 'Boxes and binders',
      secondary: 'A shelf here is a box or binder you keep discs and tapes in. Give each one an ID and, if you like, a name and how many it holds.',
    },
    {
      primary: 'Record what is in each one',
      secondary: 'Open a box or binder and use Put discs here to file discs into it.',
    },
    {
      primary: 'Print labels',
      secondary: 'Print labels makes a label with a QR code for each box or binder, so the phone app can open it by scanning.',
    },
    {
      primary: 'Find any disc',
      secondary: 'Once discs have a location, their pages and the Rip next list show where to find them.',
    },
  ],
  todo: [
    {
      primary: 'One list of problems',
      secondary: 'The app checks the library and lists what needs fixing by kind: files with no match, wrong names, possible duplicates, missing files and more.',
    },
    {
      primary: 'Fix from the row',
      secondary: 'Each row has a button that fixes it, or takes you to the place where it is fixed.',
    },
    {
      primary: 'Dismiss what you will not fix',
      secondary: 'A dismissed row leaves the list. Dismissed rows are kept, and can be brought back.',
    },
    {
      primary: 'Check names',
      secondary: 'Check names looks through every library folder for wrong episode and folder names, and for extras in the wrong folder.',
    },
    {
      primary: 'Kept up to date',
      secondary: 'The counts refresh on their own every minute. Refresh checks again now.',
    },
  ],
  activity: [
    {
      primary: 'A record of every change',
      secondary: 'Each time the app files, renames or sets aside a file, it is listed here with where the file was and where it went.',
    },
    {
      primary: 'Take a change back',
      secondary: 'Undo moves a file back to where it was. Put back returns an ignored file to the Inbox.',
    },
    {
      primary: 'When undo is not possible',
      secondary: 'Some changes cannot be taken back, for example when the file has moved again since. The row says why.',
    },
    {
      primary: 'Show one kind',
      secondary: 'The buttons above the list show only filed, renamed or ignored files.',
    },
  ],
};
