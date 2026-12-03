import {test,expect} from '@playwright/test';
test('Verbindungen filtern, Notiz erfassen und Demo-Verbindung öffnen',async({page})=>{
  await page.goto('/');
  await page.getByRole('textbox',{name:'Verbindungen suchen'}).fill('api-002');
  await page.getByRole('button',{name:/api-002/}).click();
  await expect(page.getByRole('heading',{name:'api-002'})).toBeVisible();
  await page.getByRole('textbox',{name:'Notiz'}).fill('Nur Test');
  await page.getByRole('button',{name:'Verbinden simulieren'}).click();
  await expect(page.getByRole('status')).toContainText('kein Terminal oder SSH gestartet');
  await page.keyboard.press('Control+p');
  await page.getByRole('dialog',{name:'Befehlspalette'}).getByRole('button',{name:'Massen-Neustart'}).click();
  await expect(page.getByRole('heading',{name:'Massen-Neustart'})).toBeVisible();
});
test('30 und 300 Zeilen: begrenztes Rendering, Scrollen und stabile Auswahl',async({page})=>{
  await page.goto('/');
  await page.getByRole('button',{name:'Massen-Neustart',exact:true}).click();
  const pane=page.getByTestId('restart-scroll');
  const mounted=page.getByTestId('restart-row');
  const thirty=page.getByRole('checkbox',{name:'gateway-030 auswählen'});
  for(const size of [30,300]){
    await page.getByLabel('Testlistengröße').selectOption(String(size));
    await expect(page.getByRole('table')).toHaveAttribute('aria-rowcount',String(size+1));
    expect(await mounted.count()).toBeLessThan(25);
    await pane.hover();
    await page.mouse.wheel(0,20000);
    const last=page.getByRole('checkbox',{name:'gateway-'+String(size).padStart(3,'0')+' auswählen'});
    await expect(last).toBeVisible();
    await last.uncheck();
    await expect(last).not.toBeChecked();
    expect(await pane.evaluate(el=>el.scrollTop)).toBeGreaterThan(0);
    expect(await mounted.count()).toBeLessThan(25);
  }
  await page.getByLabel('Testlistengröße').selectOption('30');
  await page.getByRole('button',{name:'Vorprüfung simulieren'}).click();
  await pane.hover();
  await page.mouse.wheel(0,20000);
  await expect(thirty).toBeVisible();
  await expect(page.getByRole('status')).toContainText('abgeschlossen');
  await expect(page.getByText('30 / 30')).toBeVisible();
  await expect(page.getByRole('row').filter({hasText:'gateway-030'})).toContainText('Bereit');
});
