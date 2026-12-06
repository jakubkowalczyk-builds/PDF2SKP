# encoding: utf-8
# pdf2sketchup/main.rb
# Core importer for scene.json — used both as standalone and via RBZ extension loader.
# No gem dependencies. SketchUp 2021+.

require 'json'
require 'sketchup.rb'

module PDF2SketchUp
  unless defined?(self::VERSION)
    VERSION = '0.1.0'
  end

  def self.import_floorplan
    chosen_file = UI.openpanel('Wybierz plik rzutu scene.json', '', 'JSON Files|*.json;||')
    return unless chosen_file && File.exist?(chosen_file)

    model = Sketchup.active_model
    begin
      data = JSON.parse(File.read(chosen_file, encoding: 'utf-8'))
    rescue => e
      UI.messagebox("Błąd odczytu JSON: #{e.message}")
      return
    end

    model.start_operation('Import PDF Floorplan', true)

    begin
      layers_manager = model.layers

      elements = data['elements'] || []
      elements.each do |el|
        tag_name = el['tag'] || 'Untagged'
        tag = layers_manager[tag_name] || layers_manager.add(tag_name)

        element_group = model.active_entities.add_group
        element_group.name = el['group_name'] || el['id'] || 'Element'
        element_group.layer = tag

        ents = element_group.entities
        z_base = el['z_base'].to_f.cm
        extrude_h = el['extrude_height'].to_f.cm

        outer = el['outer_polygon'] || []
        next if outer.empty?

        outer_pts = outer.map { |pt| Geom::Point3d.new(pt[0].to_f.cm, pt[1].to_f.cm, z_base) }
        base_face = ents.add_face(outer_pts)

        if base_face
          base_face.reverse! if base_face.normal.z < 0

          if el['holes'] && !el['holes'].empty?
            el['holes'].each do |hole|
              hole_pts = hole.map { |pt| Geom::Point3d.new(pt[0].to_f.cm, pt[1].to_f.cm, z_base) }
              begin
                hole_face = ents.add_face(hole_pts)
                hole_face.erase! if hole_face && hole_face.valid?
              rescue
                next
              end
            end
          end

          base_face.pushpull(extrude_h) if base_face.valid? && extrude_h > 0
        end
      end

      # --- Komponenty elektryki 3D (gniazdka/łączniki z DXF) ---
      components = data['components'] || []
      unless components.empty?
        # Cache definicji komponentów
        comp_cache = {}
        # katalog komponentów obok main.rb: pdf2sketchup/components/*.skp
        comp_dir = File.join(File.dirname(__FILE__), 'components')
        components.sort_by { |c| c['id'] }.each do |comp|
          begin
            tag_name = comp['tag'] || 'inw_gniazdka_łączniki'
            tag = layers_manager[tag_name] || layers_manager.add(tag_name)
            comp_name = comp['component_name'] || comp['component'] || 'unknown'
            comp_file = File.join(comp_dir, "#{comp_name}.skp")
            # alsobez rozszerzenia gdyby component_name zawieral .skp
            comp_file = File.join(comp_dir, comp_name) if File.extname(comp_name) != '' && File.exist?(File.join(comp_dir, comp_name))
            unless File.exist?(comp_file)
              # fallback: szukaj dowolnego .skp w components gdy brak dokładnego (debug)
              puts "[pdf2sketchup] Brak pliku komponentu: #{comp_file} dla #{comp['id']}"
              next
            end
            def_comp = comp_cache[comp_file]
            unless def_comp
              begin
                def_comp = model.definitions.load(comp_file)
              rescue => e
                puts "[pdf2sketchup] Błąd load #{comp_file}: #{e.message}"
                next
              end
              comp_cache[comp_file] = def_comp
            end
            next unless def_comp

            inst = model.active_entities.add_instance(def_comp, Geom::Transformation.new)
            inst.layer = tag
            inst.name = comp['id'] || comp_name

            pos = comp['position'] || [0, 0, 0]
            rot_deg = comp['rotation_deg'] ? comp['rotation_deg'].to_f : 0.0
            wall_offset = comp['wall_offset_cm'] ? comp['wall_offset_cm'].to_f : 0.05

            pt = Geom::Point3d.new(pos[0].to_f.cm, pos[1].to_f.cm, pos[2].to_f.cm)
            # obrót wokół Z w punkcie wstawienia (o ORIGIN dla offsetu)
            rot = Geom::Transformation.rotation(Geom::Point3d.new(0, 0, 0), Z_AXIS, rot_deg.degrees)
            # odsunięcie anty Z-fighting (0.5 mm) wzdłuż lokalnej osi +Y (plecy komponentu = -Y do ściany)
            if wall_offset > 0
              off_world = Geom::Vector3d.new(0, wall_offset.cm, 0).transform(rot)
              pt = pt + off_world
            end
            inst.transformation = Geom::Transformation.translation(pt) * rot
          rescue => e
            puts "[pdf2sketchup] Błąd instancji #{comp['id']}: #{e.message}"
            next
          end
        end
      end

      model.commit_operation
      msg = "Rzut zaimportowany pomyślnie! Utworzono #{data['elements'].size} elementów"
      msg += " + #{components.size} komponentów elektryki" unless components.empty?
      msg += "."
      UI.messagebox(msg)
    rescue => e
      model.abort_operation
      UI.messagebox("Błąd podczas importu: #{e.message}\n#{e.backtrace.first(5).join("\n")}")
    end
  end

  # Menu ukryte: import scene.json dostepny tylko via Ruby Console (PDF2SketchUp.import_floorplan)
  # W Extensions zostaje tylko 'Importuj Wektorowy PDF' z import_vector_pdf.rb
  unless file_loaded?(__FILE__)
    # UI.menu('Plugins').add_item('Importuj scene.json (PDF2Sketchup)') { self.import_floorplan } -- ukryte na prosbe uzytkownika
    file_loaded(__FILE__)
  end
end
