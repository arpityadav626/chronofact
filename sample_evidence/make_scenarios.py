# Synthetic scenarios (all people, numbers, IPs and places are invented). Run: python3 make.py
import os, json, io, zipfile
from pathlib import Path
O=Path("."); 
def w(p,t,enc="utf-8"): 
    p=O/p; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(t.encode(enc) if isinstance(t,str) else t)

# ---------------- Scenario A: payroll diversion, Lucknow (Android WhatsApp, e-mail with timezone, server log naive timestamps)
w("A_payroll/whatsapp_android.txt","""12/10/25, 9:05 pm - Messages and calls are end-to-end encrypted. No one outside of this chat can read them.
10/10/25, 9:05 pm - Rohit Verma created group "Accounts Team"
10/10/25, 9:07 pm - Rohit Verma: Meena ji, vendor list update kar diya?
10/10/25, 9:09 pm - Meena Kapoor: Haan sir, sirf bank details badalne baaki hain
Wait, one more thing
10/10/25, 9:15 pm - Rohit Verma: Mai abhi laptop band kar raha hoon, so raha hoon, subah baat karte hain
10/10/25, 9:41 pm - Rohit Verma: Meena, ye account number bhejo 50100234567890 payroll wale ko
10/10/25, 9:44 pm - Meena Kapoor: <Media omitted>
10/10/25, 11:58 pm - Meena Kapoor: Sir transfer ho gaya Rs 4,85,000
11/10/25, 6:30 am - Rohit Verma: Good morning
""")
w("A_payroll/whatsapp_ios.txt","""[10/10/2025, 9:20:11 PM] Rohit Verma: Meena ji call lagao 9876501234
[10/10/2025, 9:21:40 PM] Meena Kapoor: ok sir calling
[10/10/2025, 9:22:03 PM] Sunil Rao: Meena I saw the vendor change request in the portal.
Looks suspicious to me.
[11/10/2025, 7:02:00 AM] Sunil Rao: Anyone around?
""")
w("A_payroll/mail_vendor_change.eml","""Received: from mail.corp.example (10.0.5.7) by mx.example.in; Fri, 10 Oct 2025 21:05:44 +0530
From: "Rohit Verma" <rohit.verma@corp-example.in>
To: "Meena Kapoor" <meena.kapoor@corp-example.in>
Cc: finance-audit@corp-example.in
Subject: =?UTF-8?B?VmVuZG9yIGJhbmsgZGV0YWlscyDigJMgdXJnZW50?=
Date: Fri, 10 Oct 2025 09:35:12 -0500
Message-ID: <vendor-change-7781@corp-example.in>
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="BND"

--BND
Content-Type: text/plain; charset="utf-8"

Please update vendor ACME Supplies to account 50100234567890 (IFSC HDFC0001234).
Attached is the signed approval letter, exported earlier today from the finance server.

--BND
Content-Type: application/pdf; name="approval_letter.pdf"
Content-Disposition: attachment; filename="approval_letter.pdf"
Content-Transfer-Encoding: base64

JVBERi0xLjQK
--BND--
""")
w("A_payroll/finance_server_log.csv","""timestamp,user,ip_address,action,status
2025-10-10 20:58:02,rohit.verma,10.0.5.21,LOGIN,OK
2025-10-10 21:12:30,rohit.verma,10.0.5.21,EXPORT_APPROVAL_LETTER,OK
2025-10-10 21:30:11,rohit.verma,203.0.113.77,LOGIN,OK
2025-10-10 21:31:02,rohit.verma,10.0.5.21,DOWNLOAD_FILE,VENDOR_MASTER.XLSX
2025-10-10 21:33:45,meena.kapoor,10.0.5.30,UPDATE_VENDOR_BANK,OK
2025-10-10 23:55:20,meena.kapoor,10.0.5.30,TRANSFER_INITIATED,485000
2025-10-11 02:14:09,rohit.verma,198.51.100.9,LOGIN,FAILED
""")
w("A_payroll/cdr_rohit.csv","""timestamp,msisdn,cell_tower_id,azimuth,latitude,longitude,duration
2025-10-10T21:00:15+05:30,9876501234,LKO-GOMTI-12,120,26.8467,80.9462,45
2025-10-10T21:20:40+05:30,9876501234,LKO-ALAMBAGH-07,200,26.8100,80.9000,120
2025-10-10T22:05:10+05:30,9876501234,MUM-ANDHERI-31,90,19.1197,72.8468,60
2025-10-11T06:25:00+05:30,9876501234,LKO-GOMTI-12,120,26.8467,80.9462,30
""")
# telegram json
w("A_payroll/telegram_export.json",json.dumps({"name":"Side chat","type":"personal_chat","messages":[
 {"id":1,"type":"message","date":"2025-10-10T21:50:00","from":"Rohit Verma","text":"Meena, delete the approval email after transfer"},
 {"id":2,"type":"message","date":"2025-10-10T21:51:10","from":"Meena Kapoor","text":["ok sir ",{"type":"bold","text":"will do"}]},
 {"id":3,"type":"service","date":"2025-10-10T21:52:00","actor":"Rohit Verma","action":"pin_message"}]},ensure_ascii=False))
# docx statement
import docx
d=docx.Document(); d.add_heading("Statement of Sunil Rao",1)
d.add_paragraph("I am the internal auditor. On 10 October 2025 I noticed a vendor bank change request at about 9:33 PM.")
d.add_paragraph("The approval came from Rohit Verma, who earlier said he was asleep. Contact me on sunil.rao@corp-example.in or 9811122233.")
t=d.add_table(rows=2,cols=2); t.cell(0,0).text="Item"; t.cell(0,1).text="Amount"; t.cell(1,0).text="Transfer"; t.cell(1,1).text="Rs 4,85,000"
d.save(str(O/"A_payroll/auditor_statement.docx"))
# pdf with text
from reportlab.pdfgen import canvas
c=canvas.Canvas(str(O/"A_payroll/bank_statement.pdf")); c.drawString(72,780,"HDFC Bank - Statement of account 50100234567890"); c.drawString(72,760,"10-Oct-2025 23:56  NEFT CR  Rs 485,000.00  ACME SUPPLIES"); c.drawString(72,740,"Contact: helpline@hdfcbank.example"); c.save()
# html
w("A_payroll/portal_audit_trail.html","<html><head><style>.x{}</style><script>var a=1;</script></head><body><h1>Vendor portal</h1><table><tr><td>2025-10-10 21:33</td><td>meena.kapoor</td><td>Bank changed 192.0.2.50</td></tr></table></body></html>")
# scanned note (image)
from PIL import Image, ImageDraw, ImageFont
im=Image.new("RGB",(900,260),"white"); dr=ImageDraw.Draw(im); f=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",30)
dr.text((20,30),"Handwritten note (scanned): Rohit asked me to",fill="black",font=f); dr.text((20,90),"change ACME account to 50100234567890",fill="black",font=f); dr.text((20,150),"Meena Kapoor 10/10/2025",fill="black",font=f)
im.save(O/"A_payroll/scanned_note.png")

# ---------------- Scenario B: phone theft ring, Delhi-NCR (edge formats)
w("B_ring/chat_iso.txt","""2025-11-02 18:05:10 Vicky: bhai maal ready hai
2025-11-02 18:06:00 Raju: kitne ka
2025-11-02 18:06:30 Vicky: 40k
2025-11-02 19:10:00 Raju: main flight mode pe hu, kal milte hai
2025-11-02 19:40:00 Raju: phone chal gaya? call kar
""")
w("B_ring/cdr_two_numbers.csv","""timestamp,msisdn,cell_tower_id,azimuth,latitude,longitude,duration
2025-11-02T18:00:00+05:30,9000011111,DEL-CP-01,10,28.6315,77.2167,30
2025-11-02T18:40:00+05:30,9000011111,GGN-SEC29-04,60,28.4595,77.0266,90
2025-11-02T19:00:00+05:30,9000011111,BLR-WHITEFIELD-02,30,12.9698,77.7500,40
2025-11-02T18:10:00+05:30,9000022222,DEL-CP-01,10,28.6315,77.2167,30
2025-11-02T19:35:00+05:30,9000022222,NOI-SEC62-09,200,28.6270,77.3649,15
""")
w("B_ring/login_naive_epoch.csv","""time,account,src,event
1762106400,vicky_01,49.36.10.2,LOGIN
1762106460,vicky_01,106.51.20.3,LOGIN
1762106500,raju_k,49.36.10.2,DOWNLOAD
""")
w("B_ring/hindi_chat.txt","""[02/11/2025, 8:15:01 PM] राजू: भाई पैसे भेज दिए 9000022222 पर
[02/11/2025, 8:16:10 PM] विक्की: ठीक है, ✅
""","utf-8")
w("B_ring/utf16_chat.txt","[03/11/2025, 10:00:00] Amit: hello from utf-16\n[03/11/2025, 10:01:00] Amit: second line\n","utf-16")
print("made",sum(1 for _ in O.rglob('*') if _.is_file()),"files")
