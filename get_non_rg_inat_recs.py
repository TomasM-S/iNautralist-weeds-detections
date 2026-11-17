"""
Looks up non-research-grade plant observations in Australia on iNaturalist (one day) and saves
those whose taxon is on the weed list, or which are rarely observed (under 100 records in
Australia), to a CSV next to the program. Shows a small loading window while it runs.

    python get_inat_au_plants_non_rg.py                    # observed today
    python get_inat_au_plants_non_rg.py --date 2026-10-20
    python get_inat_au_plants_non_rg.py --by created       # uploaded (not observed) on that date

Needs: pip install requests
Needs weed_list.txt (tab-separated, with a 'Scientific Name' column) next to the script.
"""

import argparse
import csv
import os
import sys
import threading
import time
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


parser = argparse.ArgumentParser()
parser.add_argument('--date', default = date.today().isoformat(), help = 'YYYY-MM-DD, default today')
parser.add_argument('--by', choices = ['observed', 'created'], default = 'observed',
                    help = 'filter on the date observed or the date uploaded')
args = parser.parse_args()


# weed_list.txt is bundled inside the executable; the CSV is saved next to the executable
script_dir = os.path.dirname(os.path.abspath(__file__))
bundle_dir = getattr(sys, '_MEIPASS', script_dir)
out_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else script_dir
out_file = os.path.join(out_dir, 'inat_au_plants_{}.csv'.format(args.date))

state = {'status': 'Starting...', 'done': False, 'error': None, 'matches': 0}


def run():
    try:
        # scientific names on the target list; genus-only entries (e.g. Hordeum) match the whole genus
        list_names = []
        with open(os.path.join(bundle_dir, 'weed_list.txt'), encoding = 'utf-8-sig', newline = '') as f:
            for row in csv.DictReader(f, delimiter = '\t'):
                entry = (row['Scientific Name'] or '').strip()
                entry = entry.replace(' and hybrids', '').replace(' species aggregate', '').replace(' species', '')
                entry = entry.split(' subsp.')[0].split(' var.')[0]
                if not entry:
                    continue
                parts = entry.split('/')
                genus = parts[0].split()[0]
                list_names += [parts[0] + ' '] + [(p if ' ' in p else genus + ' ' + p) + ' ' for p in parts[1:]]
        target_names = tuple(list_names)

        # session with retries (honours 429 Retry-After) and a descriptive user agent
        session = requests.Session()
        session.headers['User-Agent'] = 'au-plant-non-rg-script/1.0'
        session.mount('https://', HTTPAdapter(max_retries = Retry(total = 5, backoff_factor = 2,
                                                                  status_forcelist = [429, 500, 502, 503, 504])))

        params = {
            'place_id': 6744,                    # Australia
            'taxon_id': 47126,                   # Plantae
            'quality_grade': 'needs_id,casual',  # everything that is not research grade
            'order_by': 'id',
            'order': 'asc',
            'per_page': 200,                     # API maximum
            'id_above': 0,                       # id_above paging avoids the 10,000 result cap of page=
        }
        params['observed_on' if args.by == 'observed' else 'created_on'] = args.date

        au_counts = {}  # taxon id -> total iNat observations in Australia
        seen = 0

        with open(out_file, 'w', encoding = 'utf-8-sig', newline = '') as out:  # utf-8-sig so Excel reads accents
            writer = csv.writer(out)
            writer.writerow(['inat_id', 'species', 'au_records', 'note'])

            while True:
                resp = session.get('https://api.inaturalist.org/v1/observations', params = params, timeout = 60)
                resp.raise_for_status()
                results = resp.json()['results']

                if not results:
                    break

                for obs in results:
                    seen += 1
                    state['status'] = 'Checked {} observations, {} matches so far'.format(seen, state['matches'])

                    taxon = obs.get('taxon') or {}  # None when nothing has been identified yet
                    name = (taxon.get('name') or '').replace('×', 'x')

                    if not name:
                        continue

                    on_list = (name + ' ').startswith(target_names)

                    # off-list taxa are only considered when identified to species level or below
                    if not on_list and taxon.get('rank') not in ('species', 'hybrid', 'subspecies', 'variety', 'form'):
                        continue

                    if taxon['id'] not in au_counts:
                        count_resp = session.get('https://api.inaturalist.org/v1/observations',
                                                 params = {'place_id': 6744, 'taxon_id': taxon['id'], 'per_page': 0},
                                                 timeout = 60)
                        count_resp.raise_for_status()
                        au_counts[taxon['id']] = count_resp.json()['total_results']
                        time.sleep(1)

                    count = au_counts[taxon['id']]

                    if on_list:
                        writer.writerow([obs['id'], name, count, ''])
                        state['matches'] += 1
                    elif count < 100:
                        writer.writerow([obs['id'], name, count, '(rarely observed)'])
                        state['matches'] += 1

                out.flush()
                params['id_above'] = results[-1]['id']

                if len(results) < params['per_page']:
                    break

                time.sleep(1)  # iNat asks for roughly 1 request per second

    except Exception as e:
        state['error'] = str(e)

    state['done'] = True


# basic loading window
root = tk.Tk()
root.title('iNaturalist weed check')
root.geometry('380x120')
root.resizable(False, False)

tk.Label(root, text = 'Loading, please wait...', pady = 10).pack()
bar = ttk.Progressbar(root, mode = 'indeterminate', length = 320)
bar.pack(pady = 5)
bar.start(15)
status_label = tk.Label(root, text = '')
status_label.pack(pady = 5)


def poll():
    status_label.config(text = state['status'])

    if not state['done']:
        root.after(200, poll)
        return

    bar.stop()
    if state['error']:
        messagebox.showerror('Error', 'Something went wrong:\n\n{}'.format(state['error']))
    else:
        messagebox.showinfo('Finished', '{} records saved to:\n{}'.format(state['matches'], out_file))
    root.destroy()


threading.Thread(target = run, daemon = True).start()
poll()
root.mainloop()