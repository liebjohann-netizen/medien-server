#!/usr/bin/env python3
"""
Kuratiertes Starter-Paket für OfflineMedia / BookSwipe:
Enthält NUR die Titel & Project-Gutenberg-IDs (keine EPUB-Dateien im Repo).

Verwendung:
  python3 scripts/starter-books.py --list          # Empfehlungen anzeigen
  python3 scripts/starter-books.py --de            # Nur deutsche Klassiker laden
  python3 scripts/starter-books.py --en --limit 50 # Top 50 englische Klassiker laden
  python3 scripts/starter-books.py                 # Alle 202 Klassiker (DE + EN) laden
"""

import argparse
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BUECHER_DIR = Path.home() / "Medien" / "Buecher"
USER_AGENT = "OfflineMedia-StarterBooks/1.0"

# (gutenberg_id, lang, "Titel - Autor")
STARTER_BOOKS: list[tuple[int, str, str]] = [
    (7205, 'de', 'Also sprach Zarathustra Ein Buch für Alle und Keinen - Friedrich Wilhelm Nietzsche'),
    (47406, 'de', 'Aphorismen zur Lebensweisheit - Arthur Schopenhauer'),
    (35312, 'de', 'Aus dem Leben eines Taugenichts Novelle - Freiherr von Joseph Eichendorff'),
    (29376, 'de', 'Bahnwärter Thiel - Gerhart Hauptmann'),
    (30821, 'de', 'Beantwortung der Frage Was ist Aufklärung - Immanuel Kant'),
    (34811, 'de', 'Buddenbrooks Verfall einer Familie - Thomas Mann'),
    (34222, 'de', 'Das Unheimliche - Sigmund Freud'),
    (21593, 'de', 'Das Urteil Eine Geschichte - Franz Kafka'),
    (41907, 'de', 'Demian Die Geschichte von Emil Sinclairs Jugend - Hermann Hesse'),
    (69327, 'de', 'Der Prozess Roman - Franz Kafka'),
    (75802, 'de', 'Der Steppenwolf - Hermann Hesse'),
    (12108, 'de', 'Der Tod in Venedig - Thomas Mann'),
    (38126, 'de', 'Der Untertan - Heinrich Mann'),
    (65661, 'de', 'Der Zauberberg. Erster Band - Thomas Mann'),
    (65662, 'de', 'Der Zauberberg. Zweiter Band - Thomas Mann'),
    (6647, 'de', 'Der Zerbrochene Krug - Heinrich von Kleist'),
    (77905, 'de', 'Deutsche Märchen gesammelt durch die Brüder Grimm - Jacob Grimm and Wilhelm Grimm'),
    (19794, 'de', 'Die Leiden des jungen Werther - Johann Wolfgang von Goethe'),
    (47804, 'de', 'Die Räuber Ein Schauspiel - Friedrich Schiller'),
    (40739, 'de', 'Die Traumdeutung - Sigmund Freud'),
    (22367, 'de', 'Die Verwandlung'),
    (34717, 'de', 'Die Verwirrungen des Zöglings Törleß - Robert Musil'),
    (2403, 'de', 'Die Wahlverwandtschaften - Johann Wolfgang von Goethe'),
    (50285, 'de', 'Dr. Mabuse, der Spieler Roman - Norbert Jacques'),
    (7202, 'de', 'Ecce homo, Wie man wird, was man ist - Friedrich Wilhelm Nietzsche'),
    (5323, 'de', 'Effi Briest - Theodor Fontane'),
    (2230, 'de', 'Faust Der Tragödie zweiter Teil - Johann Wolfgang von Goethe'),
    (21000, 'de', 'Faust Eine Tragödie [erster Teil] - Johann Wolfgang von Goethe'),
    (7203, 'de', 'Götzen-Dämmerung - Friedrich Wilhelm Nietzsche'),
    (25791, 'de', 'In der Strafkolonie - Franz Kafka'),
    (34099, 'de', 'In Stahlgewittern, aus dem Tagebuch eines Stoßtruppführers - Ernst Jünger'),
    (23393, 'de', 'Japanische Märchen'),
    (7204, 'de', 'Jenseits von Gut und Böse - Friedrich Wilhelm Nietzsche'),
    (39816, 'de', 'Macchiavellis Buch vom Fürsten - Niccolò Machiavelli'),
    (30843, 'de', 'Massenpsychologie und Ich-Analyse - Sigmund Freud'),
    (17161, 'de', 'Max und Moritz Eine Bubengeschichte in sieben Streichen - Wilhelm Busch'),
    (6341, 'de', 'Nachtstücke - E. T. A. Hoffmann'),
    (9186, 'de', 'Nathan der Weise Ein Dramatisches Gedicht, in fünf Aufzügen - Gotthold Ephraim Lessing'),
    (61543, 'de', 'Psychologische Typen - C. G. Jung'),
    (15028, 'de', 'Selbstbetrachtungen - Emperor of Rome Marcus Aurelius'),
    (2499, 'de', 'Siddhartha eine indische Dichtung - Hermann Hesse'),
    (23313, 'de', 'Tonio Kröger - Thomas Mann'),
    (49908, 'de', 'Unterm Rad - Hermann Hesse'),
    (26971, 'de', 'Utopia - Saint Thomas More'),
    (46873, 'de', 'Zum ewigen Frieden Ein philosophischer Entwurf - Immanuel Kant'),
    (86, 'en', "A Connecticut Yankee in King Arthur's Court - Mark Twain"),
    (75201, 'en', 'A farewell to arms - Ernest Hemingway'),
    (18857, 'en', 'A Journey to the Centre of the Earth - Jules Verne'),
    (1080, 'en', 'A Modest Proposal - Jonathan Swift'),
    (4217, 'en', 'A Portrait of the Artist as a Young Man - James Joyce'),
    (62, 'en', 'A princess of Mars - Edgar Rice Burroughs'),
    (2641, 'en', 'A Room with a View - E. M. Forster'),
    (244, 'en', 'A Study in Scarlet - Arthur Conan Doyle'),
    (98, 'en', 'A Tale of Two Cities - Charles Dickens'),
    (76, 'en', 'Adventures of Huckleberry Finn - Mark Twain'),
    (11, 'en', "Alice's Adventures in Wonderland"),
    (3300, 'en', 'An Inquiry into the Nature and Causes of the Wealth of Nations - Adam Smith'),
    (1399, 'en', 'Anna Karenina - graf Leo Tolstoy'),
    (45, 'en', 'Anne of Green Gables - L. M. Montgomery'),
    (1250, 'en', 'Anthem - Ayn Rand'),
    (1656, 'en', 'Apology - Plato'),
    (103, 'en', 'Around the World in Eighty Days - Jules Verne'),
    (4507, 'en', 'As a man thinketh - James Allen'),
    (70652, 'en', 'At the mountains of madness - H. P. Lovecraft'),
    (7452, 'en', 'Autobiography of a Yogi - Paramahansa Yogananda'),
    (20203, 'en', 'Autobiography of Benjamin Franklin - Benjamin Franklin'),
    (11231, 'en', 'Bartleby, the Scrivener A Story of Wall-Street - Herman Melville'),
    (16328, 'en', 'Beowulf An Anglo-Saxon Epic Poem'),
    (19942, 'en', 'Candide - Voltaire'),
    (10007, 'en', 'Carmilla - Joseph Sheridan Le Fanu'),
    (147, 'en', 'Common Sense - Thomas Paine'),
    (3090, 'en', 'Complete Original Short Stories of Guy De Maupassant - Guy de Maupassant'),
    (2554, 'en', 'Crime and Punishment - Fyodor Dostoyevsky'),
    (766, 'en', 'David Copperfield - Charles Dickens'),
    (921, 'en', 'De Profundis - Oscar Wilde'),
    (996, 'en', 'Don Quixote - Miguel de Cervantes Saavedra'),
    (345, 'en', 'Dracula - Bram Stoker'),
    (2814, 'en', 'Dubliners - James Joyce'),
    (158, 'en', 'Emma - Jane Austen'),
    (16643, 'en', 'Essays by Ralph Waldo Emerson - Ralph Waldo Emerson'),
    (84, 'en', 'Frankenstein; or, The modern Prometheus - Mary Wollstonecraft Shelley'),
    (1400, 'en', 'Great Expectations - Charles Dickens'),
    (829, 'en', "Gulliver's Travels into Several Remote Nations of the World - Jonathan Swift"),
    (219, 'en', 'Heart of Darkness - Joseph Conrad'),
    (37423, 'en', 'How We Think - John Dewey'),
    (1260, 'en', 'Jane Eyre An Autobiography - Charlotte Brontë'),
    (421, 'en', 'Kidnapped - Robert Louis Stevenson'),
    (135, 'en', 'Les Misérables - Victor Hugo'),
    (3207, 'en', 'Leviathan - Thomas Hobbes'),
    (37106, 'en', 'Little Women; Or, Meg, Jo, Beth, and Amy - Louisa May Alcott'),
    (2413, 'en', 'Madame Bovary - Gustave Flaubert'),
    (145, 'en', 'Middlemarch - George Eliot'),
    (2701, 'en', 'Moby Dick; Or, The Whale - Herman Melville'),
    (71865, 'en', 'Mrs. Dalloway - Virginia Woolf'),
    (22381, 'en', 'Myths and Legends of Ancient Greece and Rome - E. M. Berens'),
    (23, 'en', 'Narrative of the Life of Frederick Douglass, an American Slave - Frederick Douglass'),
    (600, 'en', 'Notes from the Underground - Fyodor Dostoyevsky'),
    (730, 'en', 'Oliver Twist - Charles Dickens'),
    (34901, 'en', 'On Liberty - John Stuart Mill'),
    (1228, 'en', 'On the Origin of Species By Means of Natural Selection - Charles Darwin'),
    (1946, 'en', 'On War - Carl von Clausewitz'),
    (26, 'en', 'Paradise Lost - John Milton'),
    (18269, 'en', "Pascal's Pensées - Blaise Pascal"),
    (105, 'en', 'Persuasion - Jane Austen'),
    (16, 'en', 'Peter Pan - J. M. Barrie'),
    (61262, 'en', 'Poirot Investigates - Agatha Christie'),
    (1342, 'en', 'Pride and Prejudice - Jane Austen'),
    (57333, 'en', 'Project Gutenberg Compilation of Short Stories by Chekhov - Anton Pavlovich Chekhov'),
    (60979, 'en', 'Reminiscences of a Stock Operator - Edwin Lefevre'),
    (7370, 'en', 'Second Treatise of Government - John Locke'),
    (161, 'en', 'Sense and Sensibility - Jane Austen'),
    (26184, 'en', 'Simple Sabotage Field Manual - United States. Office of Strategic Services'),
    (1600, 'en', 'Symposium - Plato'),
    (537, 'en', 'Tales of Terror and Mystery - Arthur Conan Doyle'),
    (110, 'en', "Tess of the d'Urbervilles A Pure Woman - Thomas Hardy"),
    (1661, 'en', 'The Adventures of Sherlock Holmes - Arthur Conan Doyle'),
    (74, 'en', 'The Adventures of Tom Sawyer, Complete - Mark Twain'),
    (3330, 'en', 'The Analects of Confucius (from the Chinese Classics) - Confucius'),
    (132, 'en', 'The Art of War - active 6th century B.C. Sunzi'),
    (160, 'en', 'The Awakening, and Selected Short Stories - Kate Chopin'),
    (67979, 'en', 'The Blue Castle a novel - L. M. Montgomery'),
    (28054, 'en', 'The Brothers Karamazov - Fyodor Dostoyevsky'),
    (68283, 'en', 'The call of Cthulhu - H. P. Lovecraft'),
    (215, 'en', 'The call of the wild - Jack London'),
    (14522, 'en', 'The Canterville Ghost - Oscar Wilde'),
    (1063, 'en', 'The Cask of Amontillado - Edgar Allan Poe'),
    (61, 'en', 'The Communist Manifesto - Karl Marx and Friedrich Engels'),
    (100, 'en', 'The Complete Works of William Shakespeare - William Shakespeare'),
    (14328, 'en', 'The Consolation of Philosophy - Boethius'),
    (1184, 'en', 'The Count of Monte Cristo - Alexandre Dumas and Auguste Maquet'),
    (8800, 'en', 'The divine comedy - Dante Alighieri'),
    (45109, 'en', 'The Enchiridion - Epictetus'),
    (6133, 'en', 'The Extraordinary Adventures of Arsène Lupin, Gentleman-Burglar - Maurice Leblanc'),
    (64317, 'en', 'The Great Gatsby - F. Scott Fitzgerald'),
    (389, 'en', 'The Great God Pan - Arthur Machen'),
    (2852, 'en', 'The Hound of the Baskervilles - Arthur Conan Doyle'),
    (2638, 'en', 'The Idiot - Fyodor Dostoyevsky'),
    (6130, 'en', 'The Iliad - Homer'),
    (844, 'en', 'The Importance of Being Earnest A Trivial Comedy for Serious People - Oscar Wilde'),
    (204, 'en', 'The innocence of Father Brown - G. K. Chesterton'),
    (5230, 'en', 'The Invisible Man A Grotesque Romance - H. G. Wells'),
    (159, 'en', 'The island of Doctor Moreau - H. G. Wells'),
    (140, 'en', 'The Jungle - Upton Sinclair'),
    (236, 'en', 'The Jungle Book - Rudyard Kipling'),
    (8492, 'en', 'The King in Yellow - Robert W. Chambers'),
    (940, 'en', 'The Last of the Mohicans; A narrative of 1757 - James Fenimore Cooper'),
    (41, 'en', 'The Legend of Sleepy Hollow - Washington Irving'),
    (521, 'en', 'The Life and Adventures of Robinson Crusoe - Daniel Defoe'),
    (139, 'en', 'The Lost World - Arthur Conan Doyle'),
    (1695, 'en', 'The Man Who Was Thursday A Nightmare - G. K. Chesterton'),
    (834, 'en', 'The Memoirs of Sherlock Holmes - Arthur Conan Doyle'),
    (12122, 'en', "The Monkey's Paw - W. W. Jacobs"),
    (155, 'en', 'The Moonstone - Wilkie Collins'),
    (69087, 'en', 'The murder of Roger Ackroyd - Agatha Christie'),
    (58866, 'en', 'The Murder on the Links - Agatha Christie'),
    (863, 'en', 'The Mysterious Affair at Styles - Agatha Christie'),
    (1268, 'en', 'The Mysterious Island - Jules Verne'),
    (72824, 'en', 'The mystery of the Blue Train - Agatha Christie'),
    (1685, 'en', 'The Mystery of the Yellow Room - Gaston Leroux'),
    (8438, 'en', 'The Nicomachean ethics of Aristotle - Aristotle'),
    (5000, 'en', 'The Notebooks of Leonardo Da Vinci — Complete - da Vinci Leonardo'),
    (1727, 'en', 'The Odyssey - Homer'),
    (175, 'en', 'The Phantom of the Opera - Gaston Leroux'),
    (174, 'en', 'The Picture of Dorian Gray - Oscar Wilde'),
    (5827, 'en', 'The Problems of Philosophy - Bertrand Russell'),
    (58585, 'en', 'The Prophet - Kahlil Gibran'),
    (1497, 'en', 'The Republic - Plato'),
    (108, 'en', 'The Return of Sherlock Holmes - Arthur Conan Doyle'),
    (25344, 'en', 'The Scarlet Letter - Nathaniel Hawthorne'),
    (1155, 'en', 'The Secret Adversary - Agatha Christie'),
    (974, 'en', 'The Secret Agent A Simple Tale - Joseph Conrad'),
    (113, 'en', 'The Secret Garden - Frances Hodgson Burnett'),
    (65238, 'en', 'The Secret of Chimneys - Agatha Christie'),
    (2097, 'en', 'The Sign of the Four - Arthur Conan Doyle'),
    (46333, 'en', 'The social contract & discourses - Jean-Jacques Rousseau'),
    (2397, 'en', 'The Story of My Life - Helen Keller'),
    (43, 'en', 'The strange case of Dr. Jekyll and Mr. Hyde - Robert Louis Stevenson'),
    (558, 'en', 'The Thirty-Nine Steps - John Buchan'),
    (1257, 'en', 'The three musketeers - Alexandre Dumas and Auguste Maquet'),
    (35, 'en', 'The Time Machine - H. G. Wells'),
    (209, 'en', 'The Turn of the Screw - Henry James'),
    (6087, 'en', 'The Vampyre; a Tale - John William Polidori'),
    (36, 'en', 'The war of the worlds - H. G. Wells'),
    (289, 'en', 'The Wind in the Willows - Kenneth Grahame'),
    (583, 'en', 'The Woman in White - Wilkie Collins'),
    (55, 'en', 'The Wonderful Wizard of Oz - L. Frank Baum'),
    (2147, 'en', 'The Works of Edgar Allan Poe — Volume 1 - Edgar Allan Poe'),
    (1952, 'en', 'The Yellow Wallpaper - Charlotte Perkins Gilman'),
    (12, 'en', 'Through the Looking-Glass - Lewis Carroll'),
    (120, 'en', 'Treasure Island - Robert Louis Stevenson'),
    (164, 'en', 'Twenty Thousand Leagues under the Sea - Jules Verne'),
    (4300, 'en', 'Ulysses - James Joyce'),
    (203, 'en', "Uncle Tom's Cabin - Harriet Beecher Stowe"),
    (2376, 'en', 'Up from Slavery An Autobiography - Booker T. Washington'),
    (11224, 'en', 'Utilitarianism - John Stuart Mill'),
    (205, 'en', 'Walden, and On The Duty Of Civil Disobedience - Henry David Thoreau'),
    (2600, 'en', 'War and Peace - graf Leo Tolstoy'),
    (910, 'en', 'White Fang - Jack London'),
    (36034, 'en', 'White nights, and other stories - Fyodor Dostoyevsky'),
    (58820, 'en', 'Whose Body A Lord Peter Wimsey Novel - Dorothy L. Sayers'),
    (67098, 'en', 'Winnie-the-Pooh - A. A. Milne'),
    (768, 'en', 'Wuthering Heights - Emily Brontë'),
]


def safe_name(text: str, max_len: int = 85) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return (cleaned[:max_len] or "Book").strip()


ARCHIVE_FILE = BUECHER_DIR / ".downloaded-ids.txt"


def existing_books() -> tuple[set[str], set[str]]:
    codes: set[str] = set()
    titles: set[str] = set()
    if not BUECHER_DIR.exists():
        return codes, titles
    for p in BUECHER_DIR.rglob("*.epub"):
        if ".stversions" in p.parts:
            continue
        for probe in (p.parent.name, p.stem):
            m = re.search(r"\[(pg-\d+)\]", probe, re.I)
            if m:
                codes.add(m.group(1).lower())
            titles.add(re.sub(r"\s*\[(?:pg-\d+|bk-[a-z0-9]+)\]\s*$", "", probe, flags=re.I).strip().lower())
    if ARCHIVE_FILE.exists():
        try:
            for line in ARCHIVE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split("\t")
                if parts and parts[0].strip():
                    codes.add(parts[0].strip().lower())
                if len(parts) >= 2 and parts[1].strip():
                    titles.add(parts[1].strip().lower())
        except OSError:
            pass
    return codes, titles


def record_archived_book(gid: int, label: str) -> None:
    code = f"pg-{gid}"
    title, author = (label.split(" - ", 1) + [""])[:2]
    try:
        with ARCHIVE_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"{code}\t{title.strip()}\t{author.strip()}\n")
    except OSError:
        pass


def download_epub(gid: int, dest: Path) -> bool:
    urls = [
        f"https://www.gutenberg.org/ebooks/{gid}.epub3.images",
        f"https://www.gutenberg.org/ebooks/{gid}.epub.images",
        f"https://www.gutenberg.org/cache/epub/{gid}/pg{gid}-images.epub",
    ]
    tmp = dest.with_suffix(".epub.part")
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=25) as r:
                data = r.read()
            if len(data) > 4096 and data.startswith(b"PK"):
                tmp.write_bytes(data)
                tmp.replace(dest)
                return True
        except Exception:
            tmp.unlink(missing_ok=True)
    return False


def main() -> None:
    ap = argparse.ArgumentParser(description="Lädt kuratierte gemeinfreie Klassiker (DE & EN) nach ~/Medien/Buecher.")
    ap.add_argument("--list", action="store_true", help="Nur Liste der Empfehlungen ausgeben")
    ap.add_argument("--de", action="store_true", help="Nur deutsche Bücher")
    ap.add_argument("--en", action="store_true", help="Nur englische Bücher")
    ap.add_argument("--limit", type=int, default=0, help="Maximal N Bücher laden")
    args = ap.parse_args()

    books = STARTER_BOOKS
    if args.de and not args.en:
        books = [b for b in books if b[1] == "de"]
    elif args.en and not args.de:
        books = [b for b in books if b[1] == "en"]
    if args.limit > 0:
        books = books[: args.limit]

    if args.list:
        for gid, lang, name in books:
            print(f"[{lang}] #{gid:5d}  {name}")
        print(f"\nGesamt: {len(books)} Empfehlungen (Project Gutenberg, gemeinfrei)")
        return

    BUECHER_DIR.mkdir(parents=True, exist_ok=True)
    owned_codes, owned_titles = existing_books()
    downloaded = 0
    skipped = 0

    for i, (gid, lang, label) in enumerate(books, 1):
        code = f"pg-{gid}"
        folder_base = safe_name(label, 80)
        stem_base = safe_name(label.split(" - ", 1)[0], 70)
        if code in owned_codes or folder_base.lower() in owned_titles or stem_base.lower() in owned_titles:
            skipped += 1
            continue
        folder = f"{folder_base} [{code}]"
        target_dir = BUECHER_DIR / folder
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / f"{stem_base} [{code}].epub"
        print(f"[{i}/{len(books)}] Lade ({lang}) {label}…", flush=True)
        if download_epub(gid, dest):
            downloaded += 1
            owned_codes.add(code)
            owned_titles.add(folder_base.lower())
            record_archived_book(gid, label)
        else:
            print(f"  ! Übersprungen (Download fehlgeschlagen für #{gid})", file=sys.stderr)
            try:
                target_dir.rmdir()
            except OSError:
                pass
        time.sleep(2)  # Gutenberg-Robot-Policy: höchstens alle 2 s automatisiert laden

    print(f"\nFertig: {downloaded} geladen, {skipped} bereits vorhanden.")
    sort_script = Path(__file__).resolve().parent / "auto-sort-media.py"
    if downloaded > 0 and sort_script.exists():
        print("Sortiere Bücher & lade Klappentexte…")
        subprocess.run([sys.executable, str(sort_script)], check=False)


if __name__ == "__main__":
    main()
