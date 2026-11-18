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
import subprocess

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
        with open(os.path.join(bundle_dir, 'weed_list.txt'), encoding = 'utf-8') as f:
            target_names = tuple(line.strip() + ' ' for line in f if line.strip())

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

        total_resp = session.get('https://api.inaturalist.org/v1/observations',
                                 params = dict(params, per_page = 0), timeout = 60)
        total_resp.raise_for_status()
        total = total_resp.json()['total_results']
        state['status'] = '{} observations to check'.format(total)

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
                    state['status'] = 'Checked {}/{} observations, {} matches'.format(seen, total, state['matches'])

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
                        writer.writerow([f"www.inaturalist.org/observations/{obs['id']}", name, count, ''])
                        state['matches'] += 1
                    elif count < 100:
                        writer.writerow([f"www.inaturalist.org/observations/{obs['id']}", name, count, '(rarely observed)'])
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
        try:
            if sys.platform == 'win32':
                os.startfile(out_file)
            elif sys.platform == 'darwin':
                subprocess.run(['open', out_file])
            else:
                subprocess.run(['xdg-open', out_file])
        except Exception:
            pass  # the path is already shown in the dialog, so a failed open isn't fatal

threading.Thread(target = run, daemon = True).start()
poll()
root.mainloop()
