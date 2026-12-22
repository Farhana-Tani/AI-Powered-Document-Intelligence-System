const {chromium}=require('playwright'),assert=require('assert/strict');
(async()=>{
const b=await chromium.launch({executablePath:process.env.CHROMIUM_PATH || undefined});
try {
 const p=await b.newPage({viewport:{width:1360,height:860}});
 p.setDefaultTimeout(12000);p.on('pageerror',console.error);
 const origin = 'http://127.0.0.1:5173';
 const state = await (await p.request.get(origin+'/api/documents')).json();
 assert.equal(state.total,0,'Use an empty disposable DocIntel instance for this test.');
 await p.goto(origin+'/#/upload');
 const nav=async label=>p.getByRole('link',{name:label,exact:true}).click();
 const send=async folder=>{
   const files=require('fs').readdirSync('examples/'+folder).map(f=>'examples/'+folder+'/'+f);
   await p.locator('input[type=file]').setInputFiles(files);
   await p.locator("tbody tr").filter({hasText:files[0].split('/').at(-1)}).getByText("Open").waitFor();
   await p.waitForFunction(()=>Array.from(document.querySelectorAll("tbody tr")).every(row=>row.textContent.includes('Open')));
 };
 await send('03_failure');
 await p.getByText('Open',{exact:true}).click();
 await p.getByText('Processing failed',{exact:true}).waitFor();
 await p.getByRole('button',{name:"Reprocess"}).click();
 await p.waitForFunction(()=>document.querySelectorAll("ol.events li.error").length===2);
 const text=await p.locator('main').innerText(); console.log(text);
 assert.ok(!text.includes('uploads')&&!text.includes('\\')&&!text.includes('/workspace'));
 assert.ok(text.includes('Reprocessing requested'));

 await nav('Upload');await send('01_upload');
 await nav('Review queue');await p.getByText('EV-0246',{exact:true}).first().click();
 await p.locator('label').filter({hasText:/^Total/}).locator('input').first().fill('8417.06');
 await p.getByRole('button',{name:'Save corrections'}).first().click();
 await p.getByText('Corrected',{exact:true}).first().waitFor();
 await p.getByRole('button',{name:"Reprocess"}).click();await p.getByRole('alert').waitFor();
 const message=await p.getByRole('alert').innerText();
 assert.ok(message.includes('409'));console.log('Reprocess guard:',message);
 await nav('Upload');await send('02_cross_check');await nav('Search');
 const query=async(q,mode)=>{
  await p.getByLabel('Search',{exact:true}).fill(q);
  await p.getByLabel('Mode').selectOption(mode);
  const resp=p.waitForResponse(r=>r.url().includes('/api/search?'));
  await p.getByRole('button',{name:'Search'}).click();const hits=(await (await resp).json()).results;
  console.log(mode,q,hits.map(h=>[h.invoice?.invoice_number,h.filename,h.invoice?.supplier_name]));
  return hits;
 };
 const hits=await query("vendor Northwind Traders","semantic");
 assert.ok(hits.every(h=>h.invoice.supplier_name==='Northwind Traders'));assert.equal(hits.length,4);
 await p.waitForSelector("article.inv");
 assert.equal((await query('Northwind','keyword')).length,4);
 assert.equal((await query('EV-0042','hybrid')).length,2);
 assert.equal((await query('EV-0246','keyword'))[0].invoice.total,8417.06);
 await nav('Cross-check');
 const pair=async(a,b,ref)=>{
  const box=n=>p.locator('label').filter({hasText:n}).locator('input');
  await box(a).check();await box(b).check();
  await p.getByText('Compare 2 documents',{exact:true}).click();
  await p.locator('dl.stats').waitFor();
  const results=await p.locator('dl.stats dd').allTextContents();
  console.log(a,b,'Compared, matching, different:',results);
  assert.deepEqual(results,ref);await box(a).uncheck();await box(b).uncheck();
 }
 await pair('batch_000.pdf','batch_check.xlsx',['5','4','1']);
 await pair('dup_a_000.pdf','dup_b_000.pdf',['1','1','0']);
 console.log('Browser workflow verified.');
} finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
