import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ContactEditor, FILE_HINT } from "@/app/c/[slug]/campaigns/ContactEditor";
import { contactsFromExcel } from "@/lib/api/campaignWorkspace";
import { ApiProblem } from "@/lib/api/client";
import {
  MAX_CONTACTS_PER_UPLOAD,
  SAMPLE_CSV,
  checkContacts,
  normalizePhone,
  parseCsv,
  rowsToEntries,
  type ContactEntry,
} from "@/app/c/[slug]/campaigns/contactList";

import { renderClientPage } from "./harness";

// The sheet is read on the server through a multipart upload (an XMLHttpRequest, not the
// fetch route table), so its reader is stubbed at the module.
vi.mock("@/lib/api/campaignWorkspace", async (original) => ({
  ...(await original<typeof import("@/lib/api/campaignWorkspace")>()),
  contactsFromExcel: vi.fn(),
}));

/**
 * The campaign contact list: the CSV reader, the per-row verdicts that mirror the server's
 * `normalize_phone` and `ContactIn` limits, and the editor that builds a list from a file,
 * a paste or one contact at a time.
 */

const entries = (text: string) => rowsToEntries(parseCsv(text)).entries;
/** The editor remembers a file's columns once the owner confirms them. */
const SAVES_COLUMNS = { "PUT /v1/contact-import/columns": { columns: [] } };

describe("the file hint", () => {
  it("is one line naming no script and no vertical's column", () => {
    expect(FILE_HINT).not.toMatch(/script|village|Telugu/);
  });
});

describe("reading a CSV", () => {
  it("drops a byte-order mark and reads CRLF, LF and CR line ends alike", () => {
    expect(parseCsv("﻿phone,name\r\n9876543210,Priya\n9876501234,Ravi\r9876512345,Asha")).toEqual([
      ["phone", "name"],
      ["9876543210", "Priya"],
      ["9876501234", "Ravi"],
      ["9876512345", "Asha"],
    ]);
  });

  it("keeps commas, quotes and line breaks that sit inside quoted fields", () => {
    expect(parseCsv('phone,name,note\n9876543210,"Rao, Priya","said ""call me""\nafter 5"')).toEqual([
      ["phone", "name", "note"],
      ["9876543210", "Rao, Priya", 'said "call me"\nafter 5'],
    ]);
  });

  it("reads a semicolon export and a pasted tab-separated range", () => {
    expect(parseCsv("phone;name\n9876543210;Priya")).toEqual([["phone", "name"], ["9876543210", "Priya"]]);
    expect(parseCsv("phone\tname\n9876543210\tPriya")).toEqual([["phone", "name"], ["9876543210", "Priya"]]);
  });

  it("skips blank lines, including the trailing one Excel writes", () => {
    expect(parseCsv("phone\n9876543210\n\n,\n")).toEqual([["phone"], ["9876543210"]]);
  });

  it("finds the phone and name columns by header and keeps the rest as variables", () => {
    const [row] = entries("Name,Mobile Number,appointment_time\nPriya,98765 43210,Tue 4pm");
    expect(row.phone).toBe("98765 43210");
    expect(row.name).toBe("Priya");
    expect(row.vars).toEqual({ appointment_time: "Tue 4pm" });
  });

  it("takes the column headed name over one that only contains the word, and keeps any script", () => {
    const [row] = entries("phone,Village name,Name\n9876543210,Kondapur,రామారావు");
    expect(row.name).toBe("రామారావు");
    expect(row.vars).toEqual({ "Village name": "Kondapur" });
  });

  it("takes a header that names the person over one whose name is a place or a business", () => {
    for (const person of ["Customer name", "Contact name", "Full Name", "Person", "customer_name"]) {
      const [row] = entries(`phone,Village name,Business name,${person}\n9876543210,Kondapur,Sri Traders,Ramu`);
      expect(row.name).toBe("Ramu");
      expect(row.vars).toEqual({ "Village name": "Kondapur", "Business name": "Sri Traders" });
    }
  });

  it("prefers exactly name to a person header", () => {
    const [row] = entries("phone,Customer name,Name\n9876543210,Ramu,Priya");
    expect(row.name).toBe("Priya");
    expect(row.vars).toEqual({ "Customer name": "Ramu" });
  });

  it("takes the business's own word for its callers as the person", () => {
    const text = "phone,Crop name,Farmer name\n9876543210,Cotton,Ramu";
    expect(rowsToEntries(parseCsv(text), "farmer").entries[0].name).toBe("Ramu");
    expect(rowsToEntries(parseCsv("phone,Shop name,Farmer\n9876543210,Sri Traders,Ramu"), "farmer").entries[0].name).toBe(
      "Ramu",
    );
  });

  it("never takes a place, business, thing or relative as the name while another name header exists", () => {
    const [row] = entries("phone,Company name,Name of village,Father name,Owner name\n9876543210,Sri Traders,Kondapur,Ravi,Ramu");
    expect(row.name).toBe("Ramu");
    const [crop] = entries("phone,Crop name,Product name,Lead name\n9876543210,Cotton,Seeds,Ramu");
    expect(crop.name).toBe("Ramu");
  });

  it("falls back to a non-person name header only when nothing else could be the name", () => {
    const [row] = entries("phone,Business name,city\n9876543210,Sri Traders,Guntur");
    expect(row.name).toBe("Sri Traders");
    expect(row.vars).toEqual({ city: "Guntur" });
  });

  it("takes the column that holds phone numbers, not the first header that says number", () => {
    const [row] = entries("Contact name,Registration number,Number of acres,Phone\nRamu,RK-2231,4,9876543210");
    expect(row.phone).toBe("9876543210");
    expect(row.name).toBe("Ramu");
    expect(row.vars).toEqual({ "Registration number": "RK-2231", "Number of acres": "4" });
  });

  it("prefers a column headed phone when another column's cells also read as numbers", () => {
    const [row] = entries("Customer number,Phone\n9123456780,9876543210");
    expect(row.phone).toBe("9876543210");
  });

  it("reads a file with no header as phone, then name", () => {
    const [row] = entries("9876543210,Priya,ignored");
    expect([row.phone, row.name, row.vars]).toEqual(["9876543210", "Priya", {}]);
  });

  it("keeps at most ten variables and never one called phone or name", () => {
    const header = ["phone", ...Array.from({ length: 12 }, (_, i) => `v${i}`), "name "].join(",");
    const { dropped } = rowsToEntries(parseCsv(`${header}\n9876543210`));
    expect(dropped).toEqual(["v10", "v11"]);
  });
});

describe("the server's phone rules, mirrored", () => {
  it.each([
    ["9876543210", "+919876543210"],
    ["98765 43210", "+919876543210"],
    ["09876543210", "+919876543210"],
    ["919876543210", "+919876543210"],
    ["+91 98765-43210", "+919876543210"],
    ["+14155550123", "+14155550123"],
  ])("reads %s as %s", (raw, e164) => expect(normalizePhone(raw)).toBe(e164));

  it.each(["12345", "5876543210", "++919876543210", "98765+43210", "", "phone"])(
    "refuses %j rather than guessing",
    (raw) => expect(normalizePhone(raw)).toBeNull(),
  );
});

describe("checking a list", () => {
  it("counts ready, invalid and duplicate rows, and sends only the ready ones", () => {
    const list = checkContacts(
      entries("phone,name\n9876543210,Priya\n+91 98765 43210,Again\n12345,Bad\n+14155550123,Abroad\n9876501234,Ravi"),
    );
    expect(list.counts).toEqual({ ready: 2, invalid: 2, duplicate: 1 });
    expect(list.ready).toEqual([
      { phone: "+919876543210", name: "Priya" },
      { phone: "+919876501234", name: "Ravi" },
    ]);
    const reasons = list.rows.filter((r) => r.status.kind === "invalid").map((r) =>
      r.status.kind === "invalid" ? r.status.reason : "",
    );
    expect(reasons).toEqual(["We can't read this number", "Only Indian (+91) numbers are called"]);
  });

  it("marks a row whose name or value is longer than the server takes", () => {
    const list = checkContacts([
      { id: "a", phone: "9876543210", name: "x".repeat(121), vars: {} },
      { id: "b", phone: "9876501234", name: "", vars: { note: "y".repeat(201) } },
    ]);
    expect(list.counts.invalid).toBe(2);
  });

  it("refuses a list larger than one upload takes", () => {
    const many: ContactEntry[] = Array.from({ length: MAX_CONTACTS_PER_UPLOAD + 1 }, (_, i) => ({
      id: String(i),
      phone: `98${String(i).padStart(8, "0")}`,
      name: "",
      vars: {},
    }));
    expect(checkContacts(many).refusal).toMatch(/at most 5,000/);
  });

  it("carries variables as `custom`", () => {
    expect(checkContacts(entries("phone,slot\n9876543210,4pm")).ready).toEqual([
      { phone: "+919876543210", custom: { slot: "4pm" } },
    ]);
  });
});

/** The editor with its own state, as the flow and the campaign page hold it. */
function Harness({ initial = [] }: { initial?: ContactEntry[] }) {
  const [list, setList] = useState<ContactEntry[]>(initial);
  return <ContactEditor entries={list} onChange={setList} />;
}

describe("the contact editor", () => {
  afterEach(() => vi.restoreAllMocks());

  it("imports a chosen file and reports what it found", async () => {
    await renderClientPage(<Harness />, SAVES_COLUMNS);
    const file = new File(["phone,name\n9876543210,Priya\n12345,Bad\n9876543210,Dup"], "list.csv", {
      type: "text/csv",
    });
    fireEvent.change(screen.getByLabelText("Your contacts file"), { target: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: "Add 3 rows" }));

    await screen.findByText(/Added 3 rows from list\.csv/);
    expect(screen.getByText("1 ready")).toBeTruthy();
    expect(screen.getByText(/1 can't be called/)).toBeTruthy();
    expect(screen.getByText(/1 duplicate/)).toBeTruthy();
    expect(screen.getByText("We can't read this number")).toBeTruthy();
  });

  it("reads an Excel sheet on the server and checks its rows as a CSV's", async () => {
    vi.mocked(contactsFromExcel).mockResolvedValue({ csv: "phone,name\n9876543210,Priya\n12345,Bad", rows: 2 });
    await renderClientPage(<Harness />, SAVES_COLUMNS);
    const file = new File(["not really a workbook"], "list.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    fireEvent.change(screen.getByLabelText("Your contacts file"), { target: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: "Add 2 rows" }));

    await screen.findByText(/Added 2 rows from list\.xlsx/);
    expect(screen.getByText("1 ready")).toBeTruthy();
    expect(vi.mocked(contactsFromExcel)).toHaveBeenCalledWith(expect.anything(), file);
  });

  it("says the server's reason when it cannot read an Excel sheet", async () => {
    vi.mocked(contactsFromExcel).mockRejectedValue(
      new ApiProblem(422, { title: "Unreadable sheet", detail: "This sheet has no phone column.", retryable: false }),
    );
    await renderClientPage(<Harness />, SAVES_COLUMNS);
    const file = new File(["x"], "list.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    fireEvent.change(screen.getByLabelText("Your contacts file"), { target: { files: [file] } });
    expect(await screen.findByText(/This sheet has no phone column\./)).toBeTruthy();
  });

  it("removes a row, and clears every row that will not be called in one press", async () => {
    await renderClientPage(<Harness initial={entries("phone\n9876543210\n12345\n9876543210")} />, {});
    fireEvent.click(screen.getByRole("button", { name: "Remove 2 that won't be called" }));
    expect(screen.getByText("1 ready")).toBeTruthy();
    expect(screen.queryByText(/can't be called/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Remove 9876543210" }));
    expect(screen.queryByText("1 ready")).toBeNull();
  });

  it("edits a row in place: a wrong number fixed becomes ready, and Escape keeps the old row", async () => {
    await renderClientPage(<Harness initial={entries("phone,name\n12345,Priya")} />, {});
    expect(screen.getByText("We can't read this number")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Edit 12345" }));
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Phone" }), { key: "Escape" });
    expect(screen.getByText("We can't read this number")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Edit 12345" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Phone" }), { target: { value: "98765 43210" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "Priya K" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(screen.getByText("+91 98765 43210")).toBeTruthy();
    expect(screen.getByText("Priya K")).toBeTruthy();
    expect(screen.getByText("1 ready")).toBeTruthy();
  });

  it("adds one contact, and pastes rows from a spreadsheet", async () => {
    await renderClientPage(<Harness />, SAVES_COLUMNS);
    fireEvent.click(screen.getByRole("button", { name: "Add contact" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Phone" }), { target: { value: "98765 43210" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByText("+91 98765 43210")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Paste" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Paste rows" }), {
      target: { value: "phone\tname\n9876501234\tRavi" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add these rows" }));
    fireEvent.click(screen.getByRole("button", { name: "Add 1 row" }));
    expect(screen.getByText("2 ready")).toBeTruthy();
  });

  it("asks which column is which, starting from the guess, and remembers the choice", async () => {
    const { calls } = await renderClientPage(<Harness />, {
      "PUT /v1/contact-import/columns": { columns: [] },
    });
    const file = new File(["Mobile No,Farmer name,Village,Aadhaar\n9876543210,Ramu,Kondapur,1234"], "kharif.csv", {
      type: "text/csv",
    });
    fireEvent.change(screen.getByLabelText("Your contacts file"), { target: { files: [file] } });
    expect(await screen.findByText("Which column is which?")).toBeTruthy();
    const choice = (header: string) => screen.getByRole("combobox", { name: new RegExp(`^${header}`) }) as HTMLSelectElement;
    expect(choice("Mobile No").value).toBe("phone");
    expect(choice("Farmer name").value).toBe("name");
    expect(choice("Village").value).toBe("detail");
    fireEvent.change(choice("Aadhaar"), { target: { value: "skip" } });
    fireEvent.click(screen.getByRole("button", { name: "Add 1 row" }));

    await screen.findByText(/Added 1 row from kharif\.csv\. Left out: Aadhaar\./);
    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT");
      expect(put?.path).toBe("/v1/contact-import/columns");
      expect(JSON.parse(put?.body ?? "{}")).toEqual({
        columns: [
          { header: "Mobile No", role: "phone" },
          { header: "Farmer name", role: "name" },
          { header: "Village", role: "detail" },
          { header: "Aadhaar", role: "skip" },
        ],
      });
    });
  });

  it("opens a known sheet with the business's saved choices, and holds Add until there is one phone", async () => {
    await renderClientPage(<Harness />, {
      "/v1/contact-import/columns": {
        columns: [
          { header: "contact", role: "phone" },
          { header: "plot", role: "skip" },
        ],
      },
    });
    // Let the saved columns arrive before the file is read.
    await waitFor(() => expect(screen.getByLabelText("Your contacts file")).toBeTruthy());
    await new Promise((resolve) => setTimeout(resolve, 0));
    const file = new File(["Phone,Contact,Plot\n9876500000,9876543210,4 acres"], "sheet.csv", { type: "text/csv" });
    fireEvent.change(screen.getByLabelText("Your contacts file"), { target: { files: [file] } });
    await screen.findByText("Which column is which?");
    const choice = (header: string) => screen.getByRole("combobox", { name: new RegExp(`^${header}`) }) as HTMLSelectElement;
    expect(choice("Contact").value).toBe("phone");
    expect(choice("Phone").value).toBe("detail");
    expect(choice("Plot").value).toBe("skip");

    fireEvent.change(choice("Contact"), { target: { value: "skip" } });
    expect(screen.getByRole("alert").textContent).toBe("Pick the column with phone numbers.");
    expect((screen.getByRole("button", { name: "Add 1 row" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("finds a row by search", async () => {
    await renderClientPage(<Harness initial={entries("phone,name\n9876543210,Priya\n9876501234,Ravi")} />, {});
    fireEvent.change(screen.getByRole("searchbox", { name: "Search contacts" }), { target: { value: "rav" } });
    const table = screen.getByRole("table");
    expect(within(table).queryByText("Priya")).toBeNull();
    expect(within(table).getByText("Ravi")).toBeTruthy();
  });

  it("finds a row by the number as the row prints it, or in any script's digits", async () => {
    // The row shows "+91 98765 43210"; typing what is on screen must find it.
    await renderClientPage(<Harness initial={entries("phone,name\n9876543210,Priya\n9876501234,Ravi")} />, {});
    const box = screen.getByRole("searchbox", { name: "Search contacts" });
    const table = screen.getByRole("table");

    fireEvent.change(box, { target: { value: "98765 43210" } });
    expect(within(table).getByText("Priya")).toBeTruthy();
    expect(within(table).queryByText("Ravi")).toBeNull();

    fireEvent.change(box, { target: { value: "+91 98765 01234" } });
    expect(within(table).getByText("Ravi")).toBeTruthy();
    expect(within(table).queryByText("Priya")).toBeNull();

    // The last digits typed on a Telugu keyboard (U+0C66 is Telugu zero).
    const telugu = (digits: string) =>
      [...digits].map((d) => String.fromCodePoint(0x0c66 + Number(d))).join("");
    fireEvent.change(box, { target: { value: telugu("01234") } });
    expect(within(table).getByText("Ravi")).toBeTruthy();
    expect(within(table).queryByText("Priya")).toBeNull();
  });

  it("downloads a sample built only from non-dialable demo numbers", async () => {
    const blobs: Blob[] = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
      blobs.push(blob as Blob);
      return "blob:sample";
    });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    await renderClientPage(<Harness />, SAVES_COLUMNS);
    fireEvent.click(screen.getByRole("button", { name: "Sample CSV" }));

    expect(click).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(blobs).toHaveLength(1));
    const text = await blobs[0].text();
    expect(text).toBe(SAMPLE_CSV);
    for (const [phone] of parseCsv(text).slice(1)) expect(phone.startsWith("+9199000")).toBe(true);
  });

  it("states the do-not-call rule as a fact, with no control to turn it off", async () => {
    await renderClientPage(<Harness />, SAVES_COLUMNS);
    expect(screen.getByText(/Do-not-call numbers are never dialled/)).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
  });
});
