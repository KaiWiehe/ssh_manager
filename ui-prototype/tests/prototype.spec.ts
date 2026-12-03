import {test,expect} from '@playwright/test';

test('Eleos Light: großer Baum, Ordnerauswahl, Suche und Mehrfachaktionen',async({page})=>{
  await page.goto('/');
  const tree=page.getByRole('tree',{name:'Verbindungsbaum'});
  await expect(tree).toBeVisible();
  expect(await tree.evaluate(el=>getComputedStyle(el).colorScheme)).toBe('light');
  const box=await page.locator('.tree-scroll').boundingBox();
  expect(box?.width).toBeGreaterThan(1150);
  expect(box?.height).toBeGreaterThan(550);
  const own=tree.getByRole('checkbox',{name:'Eigene Verbindungen auswählen'});
  await tree.getByRole('checkbox',{name:'web-001 auswählen'}).check();
  await expect(own).toHaveJSProperty('indeterminate',true);
  await own.check();
  await expect(page.getByRole('status')).toContainText('10 ausgewählt');
  await page.getByRole('button',{name:'Alle Ordner zuklappen'}).click();
  await expect(tree.getByRole('treeitem',{name:'web-001'})).toHaveCount(0);
  const search=page.getByRole('textbox',{name:'Verbindungen suchen'});
  await search.fill('web-001');
  const host=tree.getByRole('treeitem',{name:'web-001'});
  await expect(host).toBeVisible();
  await host.focus();
  await page.keyboard.press('Space');
  await expect(host.getByRole('checkbox')).not.toBeChecked();
  await page.keyboard.press('Space');
  await expect(host.getByRole('checkbox')).toBeChecked();
  await search.clear();
  await page.getByRole('button',{name:'Alle Ordner aufklappen'}).click();
  await page.screenshot({path:test.info().outputPath('v2-baum.png')});
  await page.getByRole('button',{name:'Massen-Neustart (10)',exact:true}).click();
  await expect(page.getByRole('table')).toHaveAttribute('aria-rowcount','11');
});

test('Vorlagenumgebung, Override, Testlauf und mehrere Dienst-Sollzustände',async({page})=>{
  await page.goto('/');
  await page.getByRole('navigation',{name:'Ansicht'}).getByRole('button',{name:'Massen-Neustart'}).click();
  await page.getByLabel('Umgebung der Vorlage').selectOption('live');
  const row=page.getByRole('row').filter({hasText:'web-001'});
  const env=row.getByLabel('Umgebung für web-001');
  await env.selectOption('test');
  await expect(env).toHaveValue('test');
  await page.getByRole('button',{name:'Für alle Server übernehmen'}).click();
  await expect(env).toHaveValue('inherit');
  await env.selectOption('test');
  await page.getByRole('checkbox',{name:'Testlauf'}).uncheck();
  await expect(page.getByText('Testlauf nicht markiert')).toBeVisible();
  await row.getByRole('button',{name:'Dienste für web-001'}).click();
  const dialog=page.getByRole('dialog',{name:'Dienste bearbeiten'});
  for(const service of ['nginx.service','demo-worker.service']){
    await dialog.getByLabel('Dienst',{exact:true}).fill(service);
    await dialog.getByRole('button',{name:'Hinzufügen'}).click();
  }
  await dialog.getByLabel('Sollzustand für nginx.service').selectOption('inaktiv');
  await dialog.getByRole('button',{name:'Übernehmen'}).click();
  await expect(row.getByRole('button',{name:'Dienste für web-001'})).toHaveText('nginx.service · inaktiv +1');
  await row.getByRole('button',{name:'Dienste für web-001'}).click();
  await expect(dialog.getByLabel('Sollzustand für nginx.service')).toHaveValue('inaktiv');
  await expect(dialog.getByLabel('Sollzustand für demo-worker.service')).toHaveValue('aktiv');
  await dialog.getByRole('button',{name:'Abbrechen'}).click();
  await page.screenshot({path:test.info().outputPath('v2-neustart.png')});
  await page.getByRole('button',{name:'Vorprüfung simulieren'}).click();
  await expect(page.getByRole('status')).toContainText('Demo-Vorprüfung abgeschlossen');
  await expect(row.getByText('bereit')).toBeVisible();
  await page.getByRole('button',{name:'Zurück zum Baum'}).click();
  await page.getByRole('navigation',{name:'Ansicht'}).getByRole('button',{name:'Massen-Neustart'}).click();
  await expect(row.getByRole('button',{name:'Dienste für web-001'})).toContainText('nginx.service');
});

test('Neustart-Liste mit 30 und 300 Servern scrollt während der Prüfung',async({page})=>{
  await page.goto('/');
  await page.getByRole('navigation',{name:'Ansicht'}).getByRole('button',{name:'Massen-Neustart'}).click();
  const scroll=page.getByTestId('restart-scroll');
  const rendered=page.getByTestId('restart-row');
  for(const size of [30,300]){
    await page.getByLabel('Testlistengröße').selectOption(String(size));
    await expect(page.getByRole('table')).toHaveAttribute('aria-rowcount',String(size+1));
    expect(await rendered.count()).toBeLessThan(25);
    await page.getByRole('button',{name:'Vorprüfung simulieren'}).click();
    await scroll.hover();
    await page.mouse.wheel(0,30000);
    const last=page.getByLabel('Umgebung für gateway-'+String(size).padStart(3,'0'));
    await expect(last).toBeVisible();
    await expect(page.getByRole('status')).toContainText('Demo-Vorprüfung abgeschlossen');
    await expect(last).toBeVisible();
    await last.selectOption('test');
    expect(await scroll.evaluate(el=>el.scrollTop)).toBeGreaterThan(0);
    expect(await rendered.count()).toBeLessThan(25);
  }
});
