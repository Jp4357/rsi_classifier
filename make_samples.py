"""Write sample CSVs for trying the app.

samples/tickets_seed.csv  - 300 tickets with a `label` column (a small labelled start)
samples/tickets_new.csv   - 3000 unlabelled tickets; the hidden `_true_label` column lets the
                            dashboard's "simulate reviewers" button play the users
"""
import csv
from pathlib import Path

import data

out = Path(__file__).parent / "samples"
out.mkdir(exist_ok=True)
texts, labels = data._synthetic(3300, seed=42)

with open(out / "tickets_seed.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["ticket_id", "text", "label"])
    for i in range(300):
        w.writerow([f"T{i:05d}", texts[i], labels[i]])

with open(out / "tickets_new.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["ticket_id", "text", "_true_label"])
    for i in range(300, 3300):
        w.writerow([f"T{i:05d}", texts[i], labels[i]])

print(f"wrote {out / 'tickets_seed.csv'} and {out / 'tickets_new.csv'}")
