# encoding: utf-8
# headless_import.rb — Uruchamiany przez SketchUp.exe w trybie headless (Option A)
# Uzycie: SketchUp.exe -RubyStartup headless_import.rb -- json_path skp_path
#   lub: sketcher via Python skp_exporter.py ktory generuje tymczasowy wrapper
#
# Dziala identycznie jak pdf2sketchup/main.rb ale bez UI.openpanel — bierze sciezki z ARGV
# i konczy Sketchup.quit po zapisie.

require 'json'
require 'sketchup.rb'

# ARGV w SketchUp RubyStartup zawiera sciezki: pierwszy arg to sciezka do tego pliku, reszta to nasze
# W zaleznosci od wywolania, ARGV moze byc puste — wtedy probujemy ENV lub pliku obok
json_path = nil
skp_path = nil

# Sposob 1: ARGV
if ARGV.length >= 2
  json_path = ARGV[0]
  skp_path = ARGV[1]
elsif ARGV.length == 1
  json_path = ARGV[0]
  skp_path = json_path.sub(/\.json$/i, '.skp')
end

# Sposob 2: plik konfiguracyjny obok skryptu (dla Python wrapper)
if json_path.nil? || skp_path.nil?
  cfg_path = File.join(File.dirname(__FILE__), 'headless_config.json')
  if File.exist?(cfg_path)
    cfg = JSON.parse(File.read(cfg_path, encoding: 'utf-8'))
    json_path ||= cfg['json_path']
    skp_path ||= cfg['skp_path']
  end
end

# Fallback: szukaj najnowszego scene.json w output/
if json_path.nil?
  candidates = Dir.glob(File.join(File.dirname(__FILE__), '..', 'output', '*.json'))
  json_path = candidates.max_by { |f| File.mtime(f) } if candidates.any?
  skp_path = json_path.sub(/\.json$/i, '.skp') if json_path
end

unless json_path && skp_path && File.exist?(json_path)
  msg = "headless_import: brak sciezek. json_path=#{json_path.inspect} skp_path=#{skp_path.inspect} ARGV=#{ARGV.inspect}"
  # Zapisz log obok
  File.open(File.join(File.dirname(__FILE__), '..', 'output', 'headless_error.log'), 'w:utf-8') { |f| f.write(msg + "\n") }
  # Nie wychodz z SketchUp w trybie interaktywnym — po prostu return
  if defined?(Sketchup) && Sketchup.respond_to?(:quit)
    Sketchup.quit if json_path.nil?
  end
  return
end

begin
  data = JSON.parse(File.read(json_path, encoding: 'utf-8'))
  model = Sketchup.active_model
  # Nowy model — wyczysc jesli pusty
  model.start_operation('Import PDF Headless', true)

  layers_manager = model.layers
  data['elements'].each do |el|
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

  model.commit_operation
  # Zapisz SKP
  # Upewnij sie ze katalog istnieje
  require 'fileutils'
  FileUtils.mkdir_p(File.dirname(skp_path))
  status = model.save(skp_path)
  # Log sukcesu
  File.open(File.join(File.dirname(skp_path), 'headless_success.log'), 'w:utf-8') do |f|
    f.write("Zapisano #{skp_path} status=#{status} elements=#{data['elements'].size}\n")
    f.write("json=#{json_path}\n")
  end
  # Wyjdz z SketchUp jesli headless
  Sketchup.quit if defined?(Sketchup) && Sketchup.respond_to?(:quit)
rescue => e
  err = "headless_import blad: #{e.message}\n#{e.backtrace.first(10).join("\n")}"
  File.open(File.join(File.dirname(skp_path || json_path) , 'headless_error.log'), 'w:utf-8') { |f| f.write(err) } rescue nil
  begin
    Sketchup.active_model.abort_operation if Sketchup.active_model
  rescue
  end
  # Nie quit przy interaktywnym bledzie — pozwol debug
end
