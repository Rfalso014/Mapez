// MIG de PRUEBA: imita las pantallas de MIG 5.0 que usa Bot Web (Facturas → Registrar en MIG), para probarlo en una PC
// sin MIG y en las pruebas automáticas (tests/test_v44_mig.py).  TODO es inventado: empresas, suplidores y cuentas.
//
//   INGRESO AL SISTEMA  (usuario, contraseña y empresa)
//   MENU PRINCIPAL      (la empresa abierta arriba; botón «Cuentas por pagar»)
//   SCP - Cuentas por Pagar → Transacciones → Registro de Creditos  →  «SCP- Creditos»
//   lupa de «Cod. Suplidor» → «SCP Consulta Suplidores» (buscar por RNC → ELEGIR)
//   SALVAR → «¿Desea salvar la transacción?» → «¿Desea imprimir el comprobante?»
//
// Se compila con el compilador de C# que trae Windows (.NET Framework 4, C# 5); lo hace solo «Abrir MIG de prueba.cmd»:
//   csc /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll SimuladorMIG.cs
//
// Variables (todas opcionales):
//   SIM_MIG_DB          dónde se guarda lo registrado (JSON)          SIM_MIG_SUPLIDORES  catálogo (codigo;nombre;…)
//   SIM_MIG_INICIO      «login» = empieza en la pantalla de entrada  SIM_MIG_EMPRESA     empresa abierta sin login
//   SIM_MIG_USUARIO / SIM_MIG_CLAVE   el usuario y la contraseña     SIM_MIG_EMPRESAS    empresas de la entrada (a|b)
//   SIM_MIG_LOGIN_LOG   anota cada intento de entrada (usuario, empresa, si entró; NUNCA la contraseña)

using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace SimuladorMIG {

public class Suplidor {
    public string Codigo, Nombre, Representante, Rnc, TipoGasto, Cuenta, DescCuenta, Retencion, Ciudad;
}

public static class Datos {
    public static string Ruta;
    public static List<Suplidor> Suplidores = new List<Suplidor>();
    public static List<Dictionary<string, object>> Registros = new List<Dictionary<string, object>>();
    public static string Empresa = "";

    static string Env(string k, string defecto) {
        string v = Environment.GetEnvironmentVariable(k);
        return string.IsNullOrEmpty(v) ? defecto : v;
    }

    public static void Cargar() {
        Ruta = Env("SIM_MIG_DB", Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "sim_mig_db.json"));
        Empresa = Env("SIM_MIG_EMPRESA", "01   EMPRESA DEMO SRL");
        string rs = Env("SIM_MIG_SUPLIDORES", "");
        if (rs != "" && File.Exists(rs)) {
            foreach (string l in File.ReadAllLines(rs, Encoding.UTF8)) {
                if (l.Trim() == "" || l.TrimStart().StartsWith("#")) continue;
                string[] p = l.Split(';');
                if (p.Length < 8) continue;
                Suplidores.Add(new Suplidor { Codigo = p[0], Nombre = p[1], Representante = p[2], Rnc = p[3], TipoGasto = p[4],
                                              Cuenta = p[5], DescCuenta = p[6], Retencion = p[7], Ciudad = "SANTO DOMINGO" });
            }
        } else {
            Suplidores.Add(new Suplidor { Codigo = "00000137", Nombre = "FERRETERIA DEMO SRL", Representante = "FERRETERIA DEMO SRL", Rnc = "401000008",
                                          TipoGasto = "02", Cuenta = "612020914", DescCuenta = "MATERIALES DE FERRETERIA", Retencion = "00", Ciudad = "SANTIAGO" });
            Suplidores.Add(new Suplidor { Codigo = "00000201", Nombre = "ASESORES DEMO", Representante = "JUAN PEREZ DEMO", Rnc = "00113918205",
                                          TipoGasto = "02", Cuenta = "612010101", DescCuenta = "HONORARIOS PROFESIONALES", Retencion = "02", Ciudad = "SANTO DOMINGO" });
            Suplidores.Add(new Suplidor { Codigo = "00000522", Nombre = "PAPELERIA DEMO", Representante = "PAPELERIA DEMO SRL", Rnc = "401000032",
                                          TipoGasto = "02", Cuenta = "", DescCuenta = "", Retencion = "00", Ciudad = "SANTO DOMINGO" });
        }
        if (File.Exists(Ruta)) {
            try {
                var lista = new JavaScriptSerializer().Deserialize<List<Dictionary<string, object>>>(File.ReadAllText(Ruta, Encoding.UTF8));
                if (lista != null) Registros = lista;
            } catch (Exception) { }
        }
    }

    public static void Guardar() {
        string dir = Path.GetDirectoryName(Path.GetFullPath(Ruta));
        if (!Directory.Exists(dir)) Directory.CreateDirectory(dir);
        File.WriteAllText(Ruta + ".tmp", new JavaScriptSerializer().Serialize(Registros), new UTF8Encoding(false));
        if (File.Exists(Ruta)) File.Delete(Ruta);
        File.Move(Ruta + ".tmp", Ruta);
    }

    public static string Usuario { get { return Env("SIM_MIG_USUARIO", "demo"); } }
    public static string Clave { get { return Env("SIM_MIG_CLAVE", "demo123"); } }
    public static string[] Empresas { get { return Env("SIM_MIG_EMPRESAS", Empresa).Split('|'); } }
    public static string LogEntrada { get { return Env("SIM_MIG_LOGIN_LOG", ""); } }
}

static class Ui {
    public static Label Rotulo(Control padre, string texto, int x, int y, int ancho) {
        var l = new Label { Text = texto, Left = x, Top = y, Width = ancho, Height = 15, AutoSize = false };
        padre.Controls.Add(l);
        return l;
    }
    // Campo con su rótulo ENCIMA; el nombre accesible es el rótulo (como lo ve una persona con un lector de pantalla).
    public static TextBox Campo(Control padre, string rotulo, int x, int y, int ancho, bool soloLeer) {
        Rotulo(padre, rotulo, x, y, ancho);
        var t = new TextBox { Left = x, Top = y + 16, Width = ancho, ReadOnly = soloLeer, AccessibleName = rotulo };
        padre.Controls.Add(t);
        return t;
    }
    public static Button Boton(Control padre, string texto, int x, int y, int ancho, EventHandler clic) {
        var b = new Button { Text = texto, Left = x, Top = y, Width = ancho, Height = 26 };
        b.Click += clic;
        padre.Controls.Add(b);
        return b;
    }
    public static double Num(string s) {
        double v;
        return double.TryParse((s ?? "").Replace(",", "").Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out v) ? Math.Round(v, 2) : 0.0;
    }
    public static string F2(double v) { return v.ToString("0.00", CultureInfo.InvariantCulture); }
    public static void Aviso(IWin32Window w, string texto) { MessageBox.Show(w, texto, "MIG", MessageBoxButtons.OK, MessageBoxIcon.Exclamation); }
}

// ---------------------------------------------------------------- INGRESO AL SISTEMA
public class FrmIngreso : Form {
    TextBox txtUsuario, txtClave;
    ComboBox cboEmpresa;
    public bool Entro;

    public FrmIngreso() {
        Name = "frmIngreso"; Text = "INGRESO AL SISTEMA"; Width = 380; Height = 230;
        StartPosition = FormStartPosition.CenterScreen; FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false;
        Ui.Rotulo(this, "Usuario", 20, 24, 90);
        txtUsuario = new TextBox { Name = "txtUsuario", Left = 120, Top = 20, Width = 220, AccessibleName = "Usuario" };
        Ui.Rotulo(this, "Contraseña", 20, 58, 90);
        txtClave = new TextBox { Name = "txtClave", Left = 120, Top = 54, Width = 220, UseSystemPasswordChar = true, AccessibleName = "Contraseña" };
        Ui.Rotulo(this, "Empresa", 20, 92, 90);
        cboEmpresa = new ComboBox { Name = "cboEmpresa", Left = 120, Top = 88, Width = 220, DropDownStyle = ComboBoxStyle.DropDownList, AccessibleName = "Empresa" };
        foreach (string e in Datos.Empresas) cboEmpresa.Items.Add(e);
        if (cboEmpresa.Items.Count > 0) cboEmpresa.SelectedIndex = 0;
        Controls.Add(txtUsuario); Controls.Add(txtClave); Controls.Add(cboEmpresa);
        var aceptar = Ui.Boton(this, "Aceptar", 120, 135, 100, Aceptar); aceptar.Name = "btnAceptar";
        var salir = Ui.Boton(this, "Salir", 240, 135, 100, delegate { Close(); }); salir.Name = "btnSalir";
        AcceptButton = aceptar;
    }

    void Aceptar(object s, EventArgs e) {
        bool ok = string.Equals(txtUsuario.Text.Trim(), Datos.Usuario, StringComparison.OrdinalIgnoreCase) && txtClave.Text == Datos.Clave;
        string empresa = cboEmpresa.SelectedItem == null ? "" : cboEmpresa.SelectedItem.ToString();
        if (Datos.LogEntrada != "")
            File.AppendAllText(Datos.LogEntrada, "usuario=" + txtUsuario.Text.Trim() + " empresa=" + empresa + " ok=" + ok + Environment.NewLine, Encoding.UTF8);
        if (!ok) {
            MessageBox.Show(this, "Usuario o contraseña incorrecta.", "MIG", MessageBoxButtons.OK, MessageBoxIcon.Error);
            txtClave.Text = "";
            return;
        }
        Datos.Empresa = empresa;
        Entro = true;
        Close();
    }
}

// ---------------------------------------------------------------- MENU PRINCIPAL
public class FrmMenu : Form {
    FrmCxP cxp;
    static readonly string[] MODULOS = { "Configuración", "Inventario", "Contabilidad", "Compras", "Bancos", "Nómina & R.H",
        "Analisis Ventas", "Cuentas por cobrar", "Cuentas por pagar", "Financiamientos", "Facturación", "Mantenimientos",
        "Producción", "Activos", "Indicadores" };

    public FrmMenu() {
        Name = "frmMenuPrincipal"; Text = "MENU PRINCIPAL"; Width = 560; Height = 360; StartPosition = FormStartPosition.CenterScreen;
        var empresa = new Label { Name = "lblEmpresa", Text = Datos.Empresa, Left = 20, Top = 12, Width = 500, Height = 24,
                                  Font = new Font("Arial", 12, FontStyle.Bold) };
        Controls.Add(empresa);
        for (int i = 0; i < MODULOS.Length; i++) {
            string m = MODULOS[i];
            var b = Ui.Boton(this, m, 20 + (i % 3) * 170, 50 + (i / 3) * 40, 160, delegate { Abrir(m); });
            b.Name = "btn" + i;
        }
    }

    void Abrir(string modulo) {
        if (modulo != "Cuentas por pagar") { Ui.Aviso(this, "Módulo no disponible en el simulador."); return; }
        if (cxp == null || cxp.IsDisposed) { cxp = new FrmCxP(); cxp.Show(this); } else cxp.Activate();
    }
}

// ---------------------------------------------------------------- SCP - Cuentas por Pagar (menú del módulo)
public class FrmCxP : Form {
    FrmCreditos creditos;

    public FrmCxP() {
        Name = "frmCxP"; Text = "SCP - Cuentas por Pagar"; Width = 600; Height = 160; StartPosition = FormStartPosition.CenterScreen;
        var menu = new MenuStrip { Name = "mnuCxP" };
        var trans = new ToolStripMenuItem("Transacciones") { Name = "mnuTransacciones" };
        var reg = new ToolStripMenuItem("Registro de Creditos") { Name = "mnuRegistroCreditos" };
        reg.Click += delegate {
            if (creditos == null || creditos.IsDisposed) { creditos = new FrmCreditos(); creditos.Show(this); } else creditos.Activate();
        };
        var deb = new ToolStripMenuItem("Registro de Debitos") { Name = "mnuRegistroDebitos" };
        deb.Click += delegate { Ui.Aviso(this, "Módulo no disponible en el simulador."); };
        trans.DropDownItems.Add(reg); trans.DropDownItems.Add(deb);
        menu.Items.Add(trans);
        menu.Items.Add(new ToolStripMenuItem("Reportes") { Name = "mnuReportes" });
        menu.Items.Add(new ToolStripMenuItem("Utilitario") { Name = "mnuUtilitario" });
        var salir = new ToolStripMenuItem("Salir del sistema") { Name = "mnuSalir" };
        salir.Click += delegate { Close(); };
        menu.Items.Add(salir);
        MainMenuStrip = menu;
        Controls.Add(menu);
    }
}

// ---------------------------------------------------------------- SCP Consulta Suplidores
public class FrmConsulta : Form {
    TextBox txtBuscar;
    ListView lista;
    string modo = "NOMBRE COMERCIAL";
    public Suplidor Elegido;

    public FrmConsulta() {
        Name = "frmConsultaSuplidores"; Text = "SCP Consulta Suplidores"; Width = 760; Height = 420;
        StartPosition = FormStartPosition.CenterParent; MinimizeBox = false; MaximizeBox = false;
        txtBuscar = new TextBox { Name = "txtBuscar", Left = 20, Top = 50, Width = 400, AccessibleName = "Buscar" };
        txtBuscar.TextChanged += delegate { Filtrar(); };
        Controls.Add(txtBuscar);
        string[] modos = { "NOMBRE COMERCIAL", "REPRESENTANTE", "CODIGO", "RNC" };
        for (int i = 0; i < modos.Length; i++) {
            string m = modos[i];
            Ui.Boton(this, m, 20 + i * 150, 12, 140, delegate { modo = m; Filtrar(); });
        }
        lista = new ListView { Name = "dgvSuplidores", Left = 20, Top = 82, Width = 700, Height = 240, View = View.Details,
                               FullRowSelect = true, MultiSelect = false, HideSelection = false };
        foreach (string c in new[] { "Codigo", "Nombre Comercial", "Representante", "Ciudad", "Rnc", "Clase", "Balance" })
            lista.Columns.Add(c, 100);
        Controls.Add(lista);
        var elegir = Ui.Boton(this, "ELEGIR", 20, 335, 120, Elegir); elegir.Name = "btnElegir";
        Filtrar();
    }

    void Filtrar() {
        string q = txtBuscar.Text.Trim().ToUpperInvariant();
        if (modo == "RNC") q = new string(q.Where(char.IsDigit).ToArray());
        lista.Items.Clear();
        foreach (var s in Datos.Suplidores) {
            string campo = modo == "RNC" ? s.Rnc : modo == "CODIGO" ? s.Codigo : modo == "REPRESENTANTE" ? s.Representante : s.Nombre;
            if (q != "" && !campo.ToUpperInvariant().Contains(q)) continue;
            var it = new ListViewItem(new[] { s.Codigo, s.Nombre, s.Representante, s.Ciudad, s.Rnc, "LOCAL", "0.00" });
            it.Tag = s;
            lista.Items.Add(it);
        }
        if (lista.Items.Count > 0) lista.Items[0].Selected = true;
    }

    void Elegir(object o, EventArgs e) {
        if (lista.SelectedItems.Count == 0) { Ui.Aviso(this, "Seleccione un suplidor de la lista."); return; }
        Elegido = (Suplidor)lista.SelectedItems[0].Tag;
        DialogResult = DialogResult.OK;
    }
}

// ---------------------------------------------------------------- SCP- Creditos (Registro de créditos)
public class FrmCreditos : Form {
    TextBox cod, nombre, rnc, cuenta, gasto, numero, ncf, fecha, retencion, bienes, servicios, descuento, subtotal, pct,
            itbis, isc, propina, otros, itbisRet, neto, concepto;
    ComboBox tipo;
    CheckBox costo;
    bool calculando;

    static readonly string[] TIPOS = { "FACTURA DE CREDITO FISCAL ELECTRONICA", "FACTURA DE CREDITO FISCAL",
        "FACTURA DE CONSUMO ELECTRONICA", "FACTURA DE CONSUMO", "COMPROBANTE DE COMPRAS ELECTRONICO", "COMPROBANTE DE COMPRAS",
        "GASTOS MENORES ELECTRONICO", "GASTOS MENORES", "NOTA DE CREDITO ELECTRONICA", "NOTA DE CREDITO",
        "GUBERNAMENTAL ELECTRONICO", "COMPROBANTE GUBERNAMENTAL", "REGIMENES ESPECIALES ELECTRONICO", "REGIMENES ESPECIALES" };

    public FrmCreditos() {
        Name = "frmCreditos"; Text = "SCP- Creditos"; Width = 900; Height = 420; StartPosition = FormStartPosition.CenterScreen;
        cod = Ui.Campo(this, "Cod. Suplidor", 20, 12, 110, true);
        var lupa = Ui.Boton(this, "...", 134, 27, 26, Buscar); lupa.Height = cod.Height; lupa.Top = cod.Top; lupa.Name = "btnBuscarSuplidor";
        nombre = Ui.Campo(this, "Nombre Comercial", 170, 12, 280, true);
        rnc = Ui.Campo(this, "R.N.C", 460, 12, 120, true);
        cuenta = Ui.Campo(this, "Cuenta Contable", 590, 12, 120, true);
        gasto = Ui.Campo(this, "Tipo Gasto", 720, 12, 140, true);

        numero = Ui.Campo(this, "Numero", 20, 70, 140, false);
        Ui.Rotulo(this, "Tipo Comprobante", 170, 70, 280);
        tipo = new ComboBox { Name = "cboTipoComprobante", Left = 170, Top = 86, Width = 280, DropDownStyle = ComboBoxStyle.DropDownList,
                              AccessibleName = "Tipo Comprobante" };
        tipo.Items.AddRange(TIPOS);
        Controls.Add(tipo);
        ncf = Ui.Campo(this, "Numero ncf", 460, 70, 120, false);
        fecha = Ui.Campo(this, "Fecha Factura", 590, 70, 120, false);
        retencion = Ui.Campo(this, "Cod. Retencion", 720, 70, 140, false);

        bienes = Ui.Campo(this, "MONTO BIENES", 20, 128, 140, false);
        servicios = Ui.Campo(this, "MONTO SERVICIOS", 170, 128, 140, false);
        descuento = Ui.Campo(this, "DESCUENTO", 320, 128, 130, false);
        subtotal = Ui.Campo(this, "SUB. TOTAL", 460, 128, 120, true);
        pct = Ui.Campo(this, "% ITBIS", 590, 128, 120, false);

        itbis = Ui.Campo(this, "ITBIS", 20, 186, 140, false);
        isc = Ui.Campo(this, "IMP. SELECTIVO", 170, 186, 140, false);
        propina = Ui.Campo(this, "PROPINA", 320, 186, 130, false);
        otros = Ui.Campo(this, "OTROS IMPUESTOS", 460, 186, 120, false);
        itbisRet = Ui.Campo(this, "ITBIS RETENIDO", 590, 186, 120, true);
        neto = Ui.Campo(this, "NETO", 720, 186, 140, true);

        concepto = Ui.Campo(this, "CONCEPTO", 20, 244, 560, false);
        costo = new CheckBox { Name = "chkItbisCosto", Text = "ITBIS LLEVADO AL COSTO", Left = 590, Top = 260, Width = 260 };
        Controls.Add(costo);
        var salvar = Ui.Boton(this, "SALVAR", 20, 310, 120, Salvar); salvar.Name = "btnSalvar";
        var cancelar = Ui.Boton(this, "CANCELAR", 150, 310, 120, delegate { Limpiar(); }); cancelar.Name = "btnCancelar";

        // MIG calcula el ITBIS con los montos (y el % ITBIS); el neto, con todo.  Si se escribe el ITBIS a mano, se respeta.
        foreach (var t in new[] { bienes, servicios, descuento, pct }) t.TextChanged += delegate { Calcular(true); };
        foreach (var t in new[] { itbis, isc, propina, otros, retencion }) t.TextChanged += delegate { Calcular(false); };
        Limpiar();
    }

    void Limpiar() {
        calculando = true;
        foreach (Control c in Controls) { var t = c as TextBox; if (t != null) t.Text = ""; }
        tipo.SelectedIndex = -1; costo.Checked = false;
        foreach (var t in new[] { bienes, servicios, descuento, isc, propina, otros, itbis, subtotal, itbisRet, neto }) t.Text = "0.00";
        pct.Text = "18.00";
        calculando = false;
    }

    void Calcular(bool conItbis) {
        if (calculando) return;
        calculando = true;
        double sub = Math.Round(Ui.Num(bienes.Text) + Ui.Num(servicios.Text) - Ui.Num(descuento.Text), 2);
        subtotal.Text = Ui.F2(sub);
        if (conItbis) itbis.Text = Ui.F2(Math.Round(sub * Ui.Num(pct.Text) / 100.0, 2));
        double it = Ui.Num(itbis.Text);
        string r = retencion.Text.Trim();
        double ret = r == "01" ? Math.Round(it * 0.30, 2) : r == "02" ? it : 0.0;
        itbisRet.Text = Ui.F2(ret);
        neto.Text = Ui.F2(Math.Round(sub + it + Ui.Num(isc.Text) + Ui.Num(propina.Text) + Ui.Num(otros.Text) - ret, 2));
        calculando = false;
    }

    void Buscar(object o, EventArgs e) {
        using (var f = new FrmConsulta()) {
            if (f.ShowDialog(this) != DialogResult.OK || f.Elegido == null) return;
            var s = f.Elegido;
            cod.Text = s.Codigo; nombre.Text = s.Nombre; rnc.Text = s.Rnc; cuenta.Text = s.Cuenta;
            gasto.Text = s.TipoGasto; retencion.Text = s.Retencion;     // MIG trae la retención del suplidor
        }
    }

    string TipoElegido { get { return tipo.SelectedIndex < 0 ? "" : tipo.Items[tipo.SelectedIndex].ToString(); } }

    void Salvar(object o, EventArgs e) {
        DateTime f;
        string error = cod.Text == "" ? "Debe elegir un suplidor."
            : cuenta.Text.Trim() == "" ? "El suplidor no tiene cuenta contable."
            : numero.Text.Trim() == "" ? "Falta el número de la factura."
            : tipo.SelectedIndex < 0 ? "Elija el tipo de comprobante."
            : ncf.Text.Trim() == "" ? "Falta el número NCF."
            : !DateTime.TryParseExact(fecha.Text.Trim(), "dd/MM/yyyy", CultureInfo.InvariantCulture, DateTimeStyles.None, out f) ? "Fecha no válida."
            : Ui.Num(subtotal.Text) <= 0 ? "Los montos no pueden estar en cero."
            : null;
        if (error == null && Datos.Registros.Any(x => Convert.ToString(x["empresa"]) == Datos.Empresa && Convert.ToString(x["rnc"]) == rnc.Text
                && Convert.ToString(x["tipo_comprobante"]) == TipoElegido && Convert.ToString(x["ncf"]) == ncf.Text.Trim()))
            error = "Ese NCF ya está registrado para este suplidor.";
        if (error != null) { Ui.Aviso(this, error); return; }
        if (MessageBox.Show(this, "¿Desea salvar la transacción?", "MIG", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
        bool imprimir = MessageBox.Show(this, "¿Desea imprimir el comprobante?", "MIG", MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.Yes;
        Datos.Registros.Add(new Dictionary<string, object> {
            { "empresa", Datos.Empresa }, { "suplidor", cod.Text }, { "rnc", rnc.Text }, { "cuenta", cuenta.Text },
            { "numero", numero.Text.Trim() }, { "tipo_comprobante", TipoElegido }, { "ncf", ncf.Text.Trim() }, { "fecha", fecha.Text.Trim() },
            { "bienes", Ui.Num(bienes.Text) }, { "servicios", Ui.Num(servicios.Text) }, { "descuento", Ui.Num(descuento.Text) },
            { "subtotal", Ui.Num(subtotal.Text) }, { "pct_itbis", Ui.Num(pct.Text) }, { "itbis", Ui.Num(itbis.Text) },
            { "isc", Ui.Num(isc.Text) }, { "propina", Ui.Num(propina.Text) }, { "otros", Ui.Num(otros.Text) },
            { "itbis_retenido", Ui.Num(itbisRet.Text) }, { "neto", Ui.Num(neto.Text) }, { "cod_retencion", retencion.Text.Trim() },
            { "itbis_al_costo", costo.Checked }, { "impreso", imprimir }, { "concepto", concepto.Text.Trim() } });
        Datos.Guardar();
        Limpiar();
    }
}

public class Contexto : ApplicationContext {
    public Contexto(bool conEntrada) {
        if (conEntrada) {
            var ingreso = new FrmIngreso();
            ingreso.FormClosed += delegate { if (ingreso.Entro) Menu(); else ExitThread(); };
            ingreso.Show();
        } else Menu();
    }
    void Menu() {
        var m = new FrmMenu();
        m.FormClosed += delegate { ExitThread(); };
        m.Show();
    }
}

static class Programa {
    [STAThread]
    static void Main() {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Datos.Cargar();
        Application.Run(new Contexto(Environment.GetEnvironmentVariable("SIM_MIG_INICIO") == "login"));
    }
}
}
