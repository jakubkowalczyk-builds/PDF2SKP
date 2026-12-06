# encoding: utf-8
# import_vector_pdf.rb — Fasada Wrapper: Rozszerzenia -> Importuj Wektorowy PDF / Importuj DXF (elektryka)
# Dwa osobne menu: PDF (ściany/podłoga) i DXF (gniazdka/łączniki). Zostawia last.json / last_dxf.json w output/ dla debug.

require 'json'
require 'sketchup.rb'
require 'fileutils'

module PDF2SketchUp
  module ImportVectorPDF
    def self.find_exe
      candidates = []
      # 1. Obok tego pliku: pdf2sketchup/exe/pdf2sketchup.exe (w RBZ full)
      candidates << File.join(File.dirname(__FILE__), 'exe', 'pdf2sketchup.exe')
      candidates << File.join(File.dirname(__FILE__), 'exe', 'pdf2sketchup-gui.exe')
      # 2. W dist/ (dev, uruchomienie z repo)
      candidates << File.expand_path('../../../dist/pdf2sketchup.exe', __FILE__)
      candidates << File.expand_path('../../../dist/pdf2sketchup-gui.exe', __FILE__)
      # 3. ENV
      candidates << ENV['PDF2SKETCHUP_EXE'] if ENV['PDF2SKETCHUP_EXE']
      candidates << ENV['SKETCHUP_EXE'] if ENV['SKETCHUP_EXE']
      candidates.each do |p|
        return p if p && File.exist?(p)
      end
      nil
    end

    def self.find_config_defaults
      cands = []
      cands << File.join(File.dirname(__FILE__), '..', '..', 'config.yaml')
      cands << File.expand_path('../../../config.yaml', __FILE__)
      cands << File.join(Dir.pwd, 'config.yaml')
      exe = find_exe
      cands << File.join(File.dirname(exe), 'config.yaml') if exe
      cands << File.join(File.dirname(exe), '..', 'config.yaml') if exe
      cands.each do |c|
        return c if File.exist?(c)
      end
      nil
    end

    # --- Pomoc: wstaw geometrię + komponenty z data (elements/components) ---
    def self.draw_scene(data)
      model = Sketchup.active_model
      model.start_operation('Import Wektorowy PDF', true)
      begin
        layers_manager = model.layers
        (data['elements'] || []).each do |el|
          tag_name = el['tag'] || 'Untagged'
          tag = layers_manager[tag_name] || layers_manager.add(tag_name)
          grp = model.active_entities.add_group
          grp.name = el['group_name'] || el['id'] || 'Element'
          grp.layer = tag
          ents = grp.entities
          z_base = el['z_base'].to_f.cm
          extrude_h = el['extrude_height'].to_f.cm
          outer = el['outer_polygon'] || []
          next if outer.empty?
          outer_pts = outer.map { |pt| Geom::Point3d.new(pt[0].to_f.cm, pt[1].to_f.cm, z_base) }
          face = ents.add_face(outer_pts)
          if face
            face.reverse! if face.normal.z < 0
            if el['holes'] && !el['holes'].empty?
              el['holes'].each do |hole|
                hole_pts = hole.map { |pt| Geom::Point3d.new(pt[0].to_f.cm, pt[1].to_f.cm, z_base) }
                begin
                  hf = ents.add_face(hole_pts)
                  hf.erase! if hf && hf.valid?
                rescue
                  next
                end
              end
            end
            face.pushpull(extrude_h) if face.valid? && extrude_h > 0
          end
        end
        # Komponenty elektryki 3D (DXF) — wspólna logika dla PDF+DXF i DXF-only
        components = data['components'] || []
        unless components.empty?
          comp_cache = {}
          comp_dir = File.join(File.dirname(__FILE__), 'components')
          components.sort_by { |c| c['id'] }.each do |comp|
            begin
              tag_name = comp['tag'] || 'inw_gniazdka_łączniki'
              tag = layers_manager[tag_name] || layers_manager.add(tag_name)
              comp_name = comp['component_name'] || comp['component'] || 'unknown'
              comp_file = File.join(comp_dir, "#{comp_name}.skp")
              comp_file = File.join(comp_dir, comp_name) if File.extname(comp_name) != '' && File.exist?(File.join(comp_dir, comp_name))
              unless File.exist?(comp_file)
                puts "[pdf2sketchup] Brak pliku komponentu: #{comp_file} dla #{comp['id']}"
                next
              end
              def_comp = comp_cache[comp_file] ||= model.definitions.load(comp_file) rescue nil
              next unless def_comp
              inst = model.active_entities.add_instance(def_comp, Geom::Transformation.new)
              inst.layer = tag
              inst.name = comp['id'] || comp_name
              pos = comp['position'] || [0, 0, 0]
              rot_deg = comp['rotation_deg'] ? comp['rotation_deg'].to_f : 0.0
              wall_offset = comp['wall_offset_cm'] ? comp['wall_offset_cm'].to_f : 0.05
              pt = Geom::Point3d.new(pos[0].to_f.cm, pos[1].to_f.cm, pos[2].to_f.cm)
              rot = Geom::Transformation.rotation(Geom::Point3d.new(0, 0, 0), Z_AXIS, rot_deg.degrees)
              if wall_offset > 0
                off_world = Geom::Vector3d.new(0, wall_offset.cm, 0).transform(rot)
                pt = pt + off_world
              end
              inst.transformation = Geom::Transformation.translation(pt) * rot
            rescue => e
              puts "[pdf2sketchup] Błąd komponentu #{comp['id']}: #{e.message}"
              next
            end
          end
        end
        model.commit_operation
        Sketchup.set_status_text("")
        msg = "Rzut został pomyślnie zaimportowany! Utworzono #{(data['elements'] || []).size} elementów"
        msg += " + #{components.size} komponentów elektryki" unless components.empty?
        msg += "."
        UI.messagebox(msg, MB_OK)
      rescue => e
        model.abort_operation
        UI.messagebox("Błąd rysowania: #{e.message}\n#{e.backtrace.first(5).join("\n")}")
      end
    end

    def self.import_vector_pdf
      # 1. Wybierz PDF — TYLKO PDF (DXF osobno w menu "Importuj DXF")
      pdf = UI.openpanel('Wybierz wektorowy PDF (DWG to PDF.pc3)', '', 'PDF Files|*.pdf;||')
      return unless pdf && File.exist?(pdf)

      exe = find_exe
      wall_h = "260"
      door_h = "210"
      parapet = "90"
      win_h = "150"
      scale_den = "50"
      begin
        cfg_path = find_config_defaults
        if cfg_path && File.exist?(cfg_path)
          require 'yaml' rescue nil
          content = File.read(cfg_path, encoding: 'utf-8') rescue ""
          wall_h = $1 if content =~ /wall_height:\s*([0-9.]+)/
          door_h = $1 if content =~ /door_height:\s*([0-9.]+)/
          parapet = $1 if content =~ /sill_height:\s*([0-9.]+)/
          if content =~ /lintel_z:\s*([0-9.]+)/
            lintel = $1.to_f
            win_h = (lintel - parapet.to_f).round.to_s
          end
          scale_den = $1 if content =~ /scale:\s*\"?1:([0-9]+)\"?/
        end
      rescue
      end

      layers = []
      suggested = []
      begin
        if exe && File.exist?(exe)
          cmd_layers = "\"#{exe}\" list-layers \"#{pdf}\""
          out_layers = `#{cmd_layers} 2>&1`
          begin
            json_str = out_layers
            if out_layers.include?('{')
              s = out_layers.index('{')
              e = out_layers.rindex('}')
              json_str = out_layers[s..e] if s && e && e >= s
            end
            data_layers = JSON.parse(json_str) rescue nil
          rescue
            data_layers = nil
          end
          if data_layers && data_layers['layers']
            layers = data_layers['layers']
            suggested = data_layers['suggested_walls'] || []
          end
        end
      rescue
        layers = []
      end

      use_html_dialog = defined?(UI::HtmlDialog)
      if use_html_dialog
        dlg = UI::HtmlDialog.new(
          dialog_title: "Import Wektorowy PDF - Parametry",
          preferences_key: "pdf2sketchup_import",
          scrollable: true,
          resizable: true,
          width: 620,
          height: 480,
          left: 200,
          top: 200,
          style: UI::HtmlDialog::STYLE_DIALOG
        )
        if layers.empty?
          checkbox_html = '<p style="color:#888;"><i>Nie wykryto warstw OCG automatycznie. Wpisz poniżej nazwy warstw ze ścianami (oddzielone przecinkiem).</i></p>'
          manual_visible = ''
        else
          checkbox_html = layers.map do |lname|
            checked = suggested.include?(lname) ? "checked" : ""
            esc = lname.gsub('&', '&amp;').gsub('<', '&lt;').gsub('"', '&quot;')
            %Q(<label style="display:block; padding:2px;"><input type="checkbox" value="#{esc}" #{checked}> #{esc}</label>)
          end.join("\n")
          manual_visible = 'style="display:none;"'
        end

        html = <<~HTML
          <!DOCTYPE html>
          <html><head><meta charset="utf-8">
          <style>
            body{font-family: sans-serif; font-size: 12px; margin: 12px;}
            label{font-size: 12px;}
            input[type=text]{width: 80px; padding: 2px; margin: 2px;}
            .grid{display: grid; grid-template-columns: 1fr 1fr; gap: 8px;}
            .wall-list{max-height: 180px; overflow-y: auto; border: 1px solid #ccc; padding: 6px; margin: 6px 0;}
            button{padding: 6px 12px; margin: 6px;}
          </style>
          </head><body>
          <h3>Import Wektorowy PDF</h3>
          <p><b>PDF:</b> #{pdf.gsub('&','&amp;')}</p>
          <p style="font-size:11px; color:#555;">Elektrykę (gniazdka/łączniki) zaimportujesz osobno: <b>Rozszerzenia → Importuj DXF (elektryka)</b> — plik DXF z warstwami E-GNIAZDA-EXST / E-LACZNIKI-EXST.</p>
          <div class="grid">
            <div><label>Skala 1: <input id="scale" type="text" value="#{scale_den}"></label></div>
            <div><label>Wys. ścian [cm]: <input id="wall_h" type="text" value="#{wall_h}"></label></div>
            <div><label>Wys. otworu drzwi [cm]: <input id="door_h" type="text" value="#{door_h}"></label></div>
            <div><label>Parapet [cm]: <input id="parapet" type="text" value="#{parapet}"></label></div>
            <div><label>Wys. otworu okna [cm]: <input id="win_h" type="text" value="#{win_h}"></label></div>
            <div><label>Strop [cm]: <input id="slab" type="text" value="20"></label></div>
          </div>
          <h4>Warstwy ścian (zaznacz warstwy z PDF na których są ściany):</h4>
          <div class="wall-list" id="wallList">
            #{checkbox_html}
          </div>
          <div id="manualWrap" #{manual_visible}>
            <label>Ręcznie (nazwy warstw, po przecinku): <input id="manualLayers" type="text" style="width: 90%;"></label>
          </div>
          <p style="font-size:11px; color:#555;">Heurystyka zaznaczyła #{suggested.size} warstw (#{suggested.join(', ')}). Odznacz/zaznacz ręcznie. Jeśli nie zaznaczysz nic, użyta zostanie heurystyka.</p>
          <div style="text-align:right;">
            <button onclick="sketchup.cancel()">Anuluj</button>
            <button onclick="submit()">Importuj PDF</button>
          </div>
          <script>
            function submit(){
              var walls = [];
              document.querySelectorAll('#wallList input[type=checkbox]:checked').forEach(function(cb){ walls.push(cb.value); });
              var manual = document.getElementById('manualLayers');
              if (manual) {
                manual.value.split(',').forEach(function(s){
                  var v = s.trim();
                  if (v) { walls.push(v); }
                });
              }
              var data = {
                scale: document.getElementById('scale').value,
                wall_h: document.getElementById('wall_h').value,
                door_h: document.getElementById('door_h').value,
                parapet: document.getElementById('parapet').value,
                win_h: document.getElementById('win_h').value,
                slab: document.getElementById('slab').value,
                walls: walls
              };
              sketchup.callback(data);
            }
          </script>
          </body></html>
        HTML

        result = nil
        dlg.add_action_callback("callback") { |ctx, data|
          result = data
          dlg.close
        }
        dlg.add_action_callback("cancel") { |ctx| dlg.close }
        dlg.set_html(html)
        dlg.show_modal
        return unless result
        if result.is_a?(String)
          begin
            result = JSON.parse(result)
          rescue
            result = {}
          end
        end
        scale_den = (result['scale'] || result[:scale] || scale_den).to_s
        wall_h = (result['wall_h'] || result[:wall_h] || wall_h).to_s
        door_h = (result['door_h'] || result[:door_h] || door_h).to_s
        parapet = (result['parapet'] || result[:parapet] || parapet).to_s
        win_h = (result['win_h'] || result[:win_h] || win_h).to_s
        selected_walls = result['walls'] || result[:walls] || []
        begin
          raise 'Skala' unless scale_den.to_i > 0
          [wall_h, door_h, parapet, win_h].each { |v| raise 'Wysokosc' unless v.to_f > 0 }
        rescue => e
          UI.messagebox("Błędne parametry: #{e.message}")
          return
        end
        parapet_f = parapet.to_f
        win_h_f = win_h.to_f
        head = parapet_f + win_h_f
      else
        prompts = ['Skala 1:', 'Wys. scian [cm]', 'Wys. otworu drzwi [cm]', 'Parapet [cm]', 'Wys. otworu okna [cm]']
        defaults = [scale_den, wall_h, door_h, parapet, win_h]
        input = UI.inputbox(prompts, defaults, 'Parametry PDF -> SketchUp (90 + win_h = nadproze)')
        return unless input
        scale_den, wall_h, door_h, parapet, win_h = input.map(&:to_s)
        begin
          raise 'Skala' unless scale_den.to_i > 0
          [wall_h, door_h, parapet, win_h].each { |v| raise 'Wysokosc' unless v.to_f > 0 }
        rescue => e
          UI.messagebox("Błędne parametry: #{e.message} (wpisz liczby, np. 50, 260, 210, 90, 150)")
          return
        end
        parapet_f = parapet.to_f
        win_h_f = win_h.to_f
        head = parapet_f + win_h_f
        selected_walls = nil
      end

      exe = find_exe
      unless exe && File.exist?(exe)
        UI.messagebox("Nie znaleziono pdf2sketchup.exe.\n\nSprawdz:\n- czy RBZ full zawiera exe/pdf2sketchup.exe\n- lub ustaw ENV PDF2SKETCHUP_EXE\n- lub poloz pdf2sketchup.exe obok Plugins/pdf2sketchup/\n\nZnalezione: #{exe.inspect}")
        return
      end

      # P0 FIX: izolowany Dir.tmpdir/pdf2sketchup, per-PDF pliki (brak re-use, brak kolizji Desktop vs repo)
      out_dir = File.join(Dir.tmpdir, 'pdf2sketchup')
      FileUtils.mkdir_p(out_dir)
      pdf_base = File.basename(pdf, File.extname(pdf)).gsub(/[^A-Za-z0-9_-]/, '_')
      pdf_base = 'scene' if pdf_base.empty?
      tmp_json = File.join(out_dir, "#{pdf_base}.scene.json")
      log_path = File.join(out_dir, "#{pdf_base}.wrapper.log")
      # kasuj stary plik przed generacją — wymusza świeżość, eliminuje stale TEST-Layout1
      begin File.delete(tmp_json) rescue nil end
      tmp_cfg_wall = nil
      if defined?(selected_walls) && selected_walls && !selected_walls.empty?
        tmp_cfg_wall = File.join(out_dir, "#{pdf_base}.wall_mapping.json")
        mapping_wall = { 'layers' => {} }
        selected_walls.each do |lname|
          up = lname.to_s.upcase
          gp = if up.include?('INT')
                 'Wall_Int_Exst'
               elsif up.include?('EXT')
                 'Wall_Ext_Exst'
               else
                 'Wall_' + up.gsub(/[^A-Z0-9]+/, '_').sub(/\A_+|_+\z/, '')
               end
          t = up.include?('INT') ? 'inw_ściany_wew' : (up.include?('EXT') ? 'inw_ściany_zew' : 'inw_ściany_zew')
          mapping_wall['layers'][lname] = { 'tag' => t, 'group_prefix' => gp }
        end
        File.open(tmp_cfg_wall, 'w:utf-8') { |f| f.write(JSON.pretty_generate(mapping_wall)) }
      end

      # TYLKO PDF — bez --dxf (elektryka osobno w menu DXF)
      cmd_base = "\"#{exe}\" process \"#{pdf}\" --output \"#{tmp_json}\" --scale 1:#{scale_den} --wall-height #{wall_h} --door-height #{door_h} --sill-height #{parapet} --lintel-z #{head} --window-height #{win_h}"
      cmd = tmp_cfg_wall ? "#{cmd_base} --config \"#{tmp_cfg_wall}\"" : cmd_base
      File.open(log_path, 'w:utf-8') { |f| f.write("CMD: #{cmd}\nPDF: #{pdf}\nOUT: #{tmp_json}\n") }
      Sketchup.set_status_text("PDF2SketchUp: konwertuje PDF → JSON (#{pdf})...")
      start_t = Time.now
      ok = false
      begin
        ok = system(cmd)
        unless ok && File.exist?(tmp_json) && File.mtime(tmp_json) > start_t
          out = `#{cmd} 2>&1` rescue ""
          File.open(log_path, 'a:utf-8') { |f| f.write("OUT: #{out}\nOK: #{ok} EXIST:#{File.exist?(tmp_json)} MTIME:#{File.exist?(tmp_json) ? File.mtime(tmp_json) : 'nil'}\n") }
        end
      rescue => e
        File.open(log_path, 'a:utf-8') { |f| f.write("ERR: #{e.message}\n#{e.backtrace.first(5).join("\n")}\n") }
        ok = false
      end

      unless File.exist?(tmp_json) && File.mtime(tmp_json) > start_t
        UI.messagebox("Błąd: nie wygenerowano aktualnego JSON dla #{File.basename(pdf)}.\n\nCMD: #{cmd}\nLog: #{log_path}\n\nSprawdź log (przycisk poniżej otwiera folder) oraz czy PDF ma warstwy (DWG to PDF.pc3). Stary plik nie został użyty — napraw błąd i spróbuj ponownie.")
        return
      end

      begin
        data = JSON.parse(File.read(tmp_json, encoding: 'utf-8'))
        # walidacja źródła — eliminuje ciche re-use
        src = data.dig('meta','source_file') || data.dig(:meta,:source_file) || ""
        if !src.empty? && src != File.basename(pdf) && File.basename(src) != File.basename(pdf)
          File.open(log_path, 'a:utf-8') { |f| f.write("WARN source_file mismatch: JSON=#{src} vs PDF=#{File.basename(pdf)}\n") }
          UI.messagebox("Ostrzeżenie: wygenerowany JSON pochodzi z innego pliku (#{src}) niż wybrany PDF (#{File.basename(pdf)}).\nSprawdź log: #{log_path}")
          return
        end
      rescue => e
        UI.messagebox("Błąd JSON: #{e.message}\n#{tmp_json}\nLog: #{log_path}")
        return
      end

      if data['meta'] && data['meta']['needs_mapping']
        available = data['meta']['available_layers'] || []
        available = available.reject { |l| l.nil? || l.empty? || l == 'UNLAYERED' }
        if available.empty?
          UI.messagebox("Heurystyka nie znalazła warstw ścian i brak listy warstw w PDF.\nSprawdź warstwy w AutoCAD (DWG to PDF.pc3).")
        else
          prompts = ['Wskaż warstwę ścian:']
          defaults = [available.first]
          list = [available.join('|')]
          input2 = UI.inputbox(prompts, defaults, list, 'Dopasuj warstwy z PDF (heurystyka nie znalazła ścian)')
          if input2
            chosen = input2[0]
            tmp_cfg = File.join(out_dir, "#{pdf_base}.retry_mapping.json")
            mapping = {
              'layers' => {
                chosen => { 'tag' => 'inw_ściany_zew', 'group_prefix' => 'Wall_Ext_Exst' }
              }
            }
            File.open(tmp_cfg, 'w:utf-8') { |f| f.write(JSON.pretty_generate(mapping)) }
            begin File.delete(tmp_json) rescue nil end
            start_t2 = Time.now
            cmd2 = "\"#{exe}\" process \"#{pdf}\" --output \"#{tmp_json}\" --config \"#{tmp_cfg}\" --scale 1:#{scale_den} --wall-height #{wall_h} --door-height #{door_h} --sill-height #{parapet} --window-height #{win_h}"
            File.open(log_path, 'a:utf-8') { |f| f.write("RETRY CMD: #{cmd2}\n") }
            ok2 = system(cmd2)
            unless ok2 && File.exist?(tmp_json) && File.mtime(tmp_json) > start_t2
              UI.messagebox("Błąd retry: nie wygenerowano JSON dla #{File.basename(pdf)}.\nLog: #{log_path}")
              return
            end
            begin
              data = JSON.parse(File.read(tmp_json, encoding: 'utf-8'))
            rescue => e
              UI.messagebox("Błąd JSON po re-map: #{e.message}\nLog: #{log_path}")
              return
            end
            File.delete(tmp_cfg) rescue nil
          end
        end
      end

      draw_scene(data)
    end

    # --- Wspólne domyślne wysokości z config.yaml (fallback sztywny) ---
    def self.read_height_defaults
      d = { "wall_h" => "260", "door_h" => "210", "parapet" => "90", "win_h" => "150", "slab" => "20" }
      begin
        cfg_path = find_config_defaults
        if cfg_path && File.exist?(cfg_path)
          content = File.read(cfg_path, encoding: 'utf-8') rescue ""
          d["wall_h"] = $1 if content =~ /wall_height:\s*([0-9.]+)/
          d["door_h"] = $1 if content =~ /door_height:\s*([0-9.]+)/
          d["parapet"] = $1 if content =~ /sill_height:\s*([0-9.]+)/
          if content =~ /lintel_z:\s*([0-9.]+)/
            lintel = $1.to_f
            d["win_h"] = (lintel - d["parapet"].to_f).round.to_s
          end
          d["slab"] = $1 if content =~ /slab_thickness:\s*([0-9.]+)/
        end
      rescue
      end
      d
    end

    # --- Pomoc: okno parametrów wysokości (tylko wysokości — DXF ma realne jednostki, bez skali) ---
    def self.prompt_heights(title, defaults)
      wall_h = defaults["wall_h"]; door_h = defaults["door_h"]
      parapet = defaults["parapet"]; win_h = defaults["win_h"]; slab = defaults["slab"]

      if defined?(UI::HtmlDialog)
        dlg = UI::HtmlDialog.new(
          dialog_title: title,
          preferences_key: "pdf2sketchup_dxf_import",
          scrollable: true,
          resizable: true,
          width: 460,
          height: 360,
          left: 200,
          top: 200,
          style: UI::HtmlDialog::STYLE_DIALOG
        )
        html = <<~HTML
          <!DOCTYPE html>
          <html><head><meta charset="utf-8">
          <style>
            body{font-family: sans-serif; font-size: 12px; margin: 12px;}
            label{font-size: 12px; display:block; margin:6px 0;}
            input[type=text]{width: 90px; padding: 2px; margin: 2px;}
            button{padding: 6px 12px; margin: 6px;}
          </style>
          </head><body>
          <h3>Import DXF (rzut + elektryka)</h3>
          <label>Wys. ścian [cm]: <input id="wall_h" type="text" value="#{wall_h}"></label>
          <label>Wys. otworu drzwi [cm]: <input id="door_h" type="text" value="#{door_h}"></label>
          <label>Parapet [cm]: <input id="parapet" type="text" value="#{parapet}"></label>
          <label>Wys. otworu okna [cm]: <input id="win_h" type="text" value="#{win_h}"></label>
          <label>Strop [cm]: <input id="slab" type="text" value="#{slab}"></label>
          <div style="text-align:right;">
            <button onclick="sketchup.cancel()">Anuluj</button>
            <button onclick="submit()">Importuj DXF</button>
          </div>
          <script>
            function submit(){
              sketchup.callback({
                wall_h: document.getElementById('wall_h').value,
                door_h: document.getElementById('door_h').value,
                parapet: document.getElementById('parapet').value,
                win_h: document.getElementById('win_h').value,
                slab: document.getElementById('slab').value
              });
            }
          </script>
          </body></html>
        HTML
        result = nil
        dlg.add_action_callback("callback") { |ctx, data| result = data; dlg.close }
        dlg.add_action_callback("cancel") { |ctx| dlg.close }
        dlg.set_html(html)
        dlg.show_modal
        return nil unless result
        if result.is_a?(String)
          begin
            result = JSON.parse(result)
          rescue
            result = {}
          end
        end
        return {
          "wall_h" => (result['wall_h'] || result[:wall_h] || wall_h).to_s,
          "door_h" => (result['door_h'] || result[:door_h] || door_h).to_s,
          "parapet" => (result['parapet'] || result[:parapet] || parapet).to_s,
          "win_h" => (result['win_h'] || result[:win_h] || win_h).to_s,
          "slab" => (result['slab'] || result[:slab] || slab).to_s,
        }
      else
        prompts = ['Wys. scian [cm]', 'Wys. otworu drzwi [cm]', 'Parapet [cm]', 'Wys. otworu okna [cm]', 'Strop [cm]']
        defaults_arr = [wall_h, door_h, parapet, win_h, slab]
        input = UI.inputbox(prompts, defaults_arr, title)
        return nil unless input
        return {
          "wall_h" => input[0].to_s, "door_h" => input[1].to_s,
          "parapet" => input[2].to_s, "win_h" => input[3].to_s, "slab" => input[4].to_s,
        }
      end
    end

    # --- Import DXF: ściany (A-WALL-*) + elektryka (E-*) w jednym kroku ---
    def self.import_dxf_full
      dxf = UI.openpanel('Wybierz DXF (rzut + elektryka)', '', 'DXF Files|*.dxf;||')
      return unless dxf && File.exist?(dxf)

      exe = find_exe
      unless exe && File.exist?(exe)
        UI.messagebox("Nie znaleziono pdf2sketchup.exe.\n\nSprawdz:\n- czy RBZ full zawiera exe/pdf2sketchup.exe\n- lub ustaw ENV PDF2SKETCHUP_EXE\n- lub poloz pdf2sketchup.exe obok Plugins/pdf2sketchup/\n\nZnalezione: #{exe.inspect}")
        return
      end

      defaults = read_height_defaults
      h = prompt_heights('Import DXF (rzut + elektryka)', defaults)
      return unless h
      wall_h = h["wall_h"]; door_h = h["door_h"]
      parapet = h["parapet"]; win_h = h["win_h"]; slab = h["slab"]
      begin
        raise 'Skala' unless wall_h.to_f > 0
        [wall_h, door_h, parapet, win_h, slab].each { |v| raise 'Wysokosc' unless v.to_f >= 0 }
      rescue => e
        UI.messagebox("Błędne parametry: #{e.message}")
        return
      end

      out_dir = File.join(Dir.tmpdir, 'pdf2sketchup')
      FileUtils.mkdir_p(out_dir)
      dxf_base = File.basename(dxf, File.extname(dxf)).gsub(/[^A-Za-z0-9_-]/, '_')
      dxf_base = 'rzut' if dxf_base.empty?
      tmp_json = File.join(out_dir, "#{dxf_base}.dxf.json")
      log_path = File.join(out_dir, "#{dxf_base}.dxf.wrapper.log")
      begin File.delete(tmp_json) rescue nil end
      cmd = "\"#{exe}\" process-dxf \"#{dxf}\" --output \"#{tmp_json}\" --wall-height #{wall_h} --door-height #{door_h} --sill-height #{parapet} --window-height #{win_h} --slab-thickness #{slab}"
      File.open(log_path, 'w:utf-8') { |f| f.write("CMD: #{cmd}\nDXF: #{dxf}\nOUT: #{tmp_json}\n") }
      Sketchup.set_status_text("PDF2SketchUp: konwertuje DXF (rzut + elektryka) → JSON (#{dxf})...")
      start_t = Time.now
      ok = false
      begin
        ok = system(cmd)
        unless ok && File.exist?(tmp_json) && File.mtime(tmp_json) > start_t
          out = `#{cmd} 2>&1` rescue ""
          File.open(log_path, 'a:utf-8') { |f| f.write("OUT: #{out}\nOK: #{ok} EXIST:#{File.exist?(tmp_json)} MTIME:#{File.exist?(tmp_json) ? File.mtime(tmp_json) : 'nil'}\n") }
        end
      rescue => e
        File.open(log_path, 'a:utf-8') { |f| f.write("ERR: #{e.message}\n#{e.backtrace.first(5).join("\n")}\n") }
        ok = false
      end

      unless File.exist?(tmp_json) && File.mtime(tmp_json) > start_t
        UI.messagebox("Błąd: nie wygenerowano aktualnego JSON dla #{File.basename(dxf)}.\n\nCMD: #{cmd}\nLog: #{log_path}\n\nSprawdź log oraz czy DXF ma geometrię na warstwach A-WALL-* / A-FLOOR-* i bloki na E-GNIAZDA-EXST / E-LACZNIKI-EXST. Stary plik nie został użyty.")
        return
      end

      begin
        data = JSON.parse(File.read(tmp_json, encoding: 'utf-8'))
        src = data.dig('meta','source_file') || data.dig(:meta,:source_file) || ""
        if !src.empty? && src != File.basename(dxf) && File.basename(src) != File.basename(dxf)
          File.open(log_path, 'a:utf-8') { |f| f.write("WARN source_file mismatch DXF: JSON=#{src} vs DXF=#{File.basename(dxf)}\n") }
          UI.messagebox("Ostrzeżenie: JSON pochodzi z innego pliku (#{src}) niż wybrany DXF (#{File.basename(dxf)}).\nLog: #{log_path}")
          return
        end
      rescue => e
        UI.messagebox("Błąd JSON DXF: #{e.message}\n#{tmp_json}\nLog: #{log_path}")
        return
      end

      draw_scene(data)
    end

    unless file_loaded?(__FILE__)
      UI.menu('Extensions').add_item('Importuj DXF (rzut + elektryka)') { self.import_dxf_full }
      file_loaded(__FILE__)
    end
  end
end
